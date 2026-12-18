"""Histórico permanente de lançamentos, separado da fila operacional.

Formato: <projeto>/historico/AAAA-MM.jsonl — um arquivo por mês, uma linha
JSON por lançamento. Excluir um registro aqui NÃO altera a planilha do Google
(nem o item no banco: ele é marcado como excluído do histórico para a
varredura não recriá-lo). A Fila (banco SQLite) é operacional; este arquivo
é o arquivo permanente do que foi lançado.
"""
import json
import logging
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("editais.history")

# Serializa o check-append: o backfill pode rodar em threads concorrentes
# (limpeza diária na subida x GET /api/history x lançamento) e cada uma lê
# as chaves existentes antes de escrever — sem lock, as duas escrevem os
# mesmos registros e o JSONL ganha duplicados.
_WRITE_LOCK = threading.RLock()


def history_dir(settings) -> Path:
    return Path(settings.base_dir) / "historico"


def _norm(s) -> str:
    h = unicodedata.normalize("NFKD", str(s or ""))
    h = "".join(c for c in h if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", h)).strip()


def _parse_dt(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def confianca_geral(item) -> int:
    flags = item.get("flags") or {}
    if flags.get("confianca_geral") is not None:
        try:
            return int(flags["confianca_geral"])
        except (TypeError, ValueError):
            pass
    conf = item.get("confidence") or {}
    data = item.get("data") or {}
    vals = []
    for k, v in conf.items():
        try:
            vals.append(float(v or 0))
        except (TypeError, ValueError):
            vals.append(0.0)
    return round(sum(vals) / len(vals) * 100) if vals else 0


def record_from_item(item, launch_type: str | None = None) -> dict:
    flags = item.get("flags") or {}
    data = item.get("data") or {}
    launched_at = item.get("launched_at") or datetime.now().astimezone().isoformat(timespec="seconds")
    return {
        "id": item.get("id"),
        "data_hora_lancamento": launched_at,
        "nome_arquivo": item.get("filename") or "",
        "hash_arquivo": item.get("file_hash") or "",
        "num_pregao": data.get("num_pregao") or "",
        "orgao": data.get("orgao") or "",
        "linha_planilha": item.get("sheet_row"),
        "confianca_geral": confianca_geral(item),
        "tipo": launch_type or item.get("launch_type") or flags.get("launch_type") or "manual",
        "dados": data,
        "confianca": item.get("confidence") or {},
        "evidencia": item.get("evidence") or {},
        "alertas": item.get("alerts") or [],
        "flags": flags,
    }


def _month_file(settings, month_key: str) -> Path:
    return history_dir(settings) / f"{month_key}.jsonl"


def _existing_keys(settings) -> tuple[set, set]:
    ids, hashes = set(), set()
    d = history_dir(settings)
    if d.exists():
        for f in sorted(d.glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("id") is not None:
                    ids.add(rec["id"])
                if rec.get("hash_arquivo"):
                    hashes.add(rec["hash_arquivo"])
    return ids, hashes


def append_history(item, launch_type: str | None = None, settings=None) -> bool:
    from app.config import get_settings

    settings = settings or get_settings()
    rec = record_from_item(item, launch_type)
    with _WRITE_LOCK:
        ids, hashes = _existing_keys(settings)
        if rec["id"] in ids or (rec["hash_arquivo"] and rec["hash_arquivo"] in hashes):
            return False
        launched = _parse_dt(rec["data_hora_lancamento"]) or datetime.now()
        path = _month_file(settings, launched.strftime("%Y-%m"))
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True


def backfill_history(settings=None) -> int:
    """Garante registro no JSONL para todo lançado do banco (exceto excluídos)."""
    from app import db
    from app.config import get_settings

    settings = settings or get_settings()
    added = 0
    with _WRITE_LOCK:
        for item in db.list_items(limit=10000):
            if item.get("status") != "launched":
                continue
            if (item.get("flags") or {}).get("historico_excluido"):
                continue
            if append_history(item, settings=settings):
                added += 1
    if added:
        log.info("Histórico: %s registro(s) gerado(s) por backfill.", added)
    return added


def read_history(settings=None, period: str = "tudo", query: str = "") -> list[dict]:
    from app.config import get_settings

    settings = settings or get_settings()
    today = datetime.now().astimezone().date()
    wanted = {
        "hoje": lambda d: d == today,
        "ontem": lambda d: d == today - timedelta(days=1),
        "mes": lambda d: (d.year, d.month) == (today.year, today.month),
    }.get(period)
    records = []
    d = history_dir(settings)
    if d.exists():
        for f in sorted(d.glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if wanted:
                    dt = _parse_dt(rec.get("data_hora_lancamento"))
                    if not dt or not wanted(dt.date()):
                        continue
                if query:
                    hay = _norm(" ".join(str(rec.get(k) or "") for k in
                                         ("nome_arquivo", "num_pregao", "orgao", "hash_arquivo")))
                    if _norm(query) not in hay:
                        continue
                records.append(rec)
    records.sort(key=lambda r: (str(r.get("data_hora_lancamento") or ""), r.get("id") or 0), reverse=True)
    return records


def find_by_hash_or_name(settings=None, file_hash: str | None = None, filename: str | None = None):
    from app.config import get_settings

    settings = settings or get_settings()
    d = history_dir(settings)
    by_name = None
    if d.exists():
        for f in sorted(d.glob("*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if file_hash and rec.get("hash_arquivo") == file_hash:
                    return rec
                if filename and rec.get("nome_arquivo") == filename and by_name is None:
                    by_name = rec
    return by_name


def delete_history_records(ids, settings=None) -> int:
    """Remove os registros dos JSONL (a planilha do Google NÃO é alterada) e
    marca os itens no banco como historico_excluido para não voltarem no backfill."""
    from app import db
    from app.config import get_settings

    settings = settings or get_settings()
    wanted = {int(i) for i in ids if i}
    if not wanted:
        return 0
    removed = 0
    with _WRITE_LOCK:
        d = history_dir(settings)
        if d.exists():
            for f in sorted(d.glob("*.jsonl")):
                kept = []
                for line in f.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        kept.append(line)
                        continue
                    if rec.get("id") in wanted:
                        removed += 1
                    else:
                        kept.append(line)
                f.write_text("".join(l + "\n" for l in kept), encoding="utf-8")
        for item_id in wanted:
            item = db.get_item(item_id)
            if item:
                flags = dict(item.get("flags") or {})
                flags["historico_excluido"] = True
                db.update_item(item_id, flags=flags)
    return removed


def schedule_daily_cleanup(settings=None) -> None:
    """À meia-noite (e ao subir): garante o backfill do histórico. Itens
    lançados pendentes de registro entram no arquivo do mês do lançamento."""
    def run():
        try:
            backfill_history(settings)
        except Exception:
            log.exception("Backfill inicial do histórico falhou.")
        while True:
            now = datetime.now().astimezone()
            midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            time.sleep(max(1.0, (midnight - now).total_seconds() + 2))
            try:
                backfill_history(settings)
            except Exception:
                log.exception("Limpeza diária do histórico falhou.")

    threading.Thread(target=run, daemon=True).start()
