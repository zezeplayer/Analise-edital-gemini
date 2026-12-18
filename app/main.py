import logging
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi import BackgroundTasks

from app import db
from app.config import get_settings
from app.extractors import SUPPORTED_EXTS, sha256_of
from app.fields import FIELD_KEYS, LABELS
from app.processing import DuplicateLaunchError, launch_item, process_item
from app.stats import build_stats
from app.validators import validate_and_normalize
from app.watcher import count_pending, scan_folder, schedule_startup_scan, start_watcher, stop_watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("editais")

TEMPLATE = Path(__file__).parent / "templates" / "index.html"
ASSETS_DIR = Path(__file__).parent / "templates" / "assets"


def _asset(filename: str):
    path = ASSETS_DIR / filename
    if not path.exists():
        raise HTTPException(404, "Asset não encontrado.")
    return FileResponse(path, media_type="image/png")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    db.init_db()
    start_watcher(settings.watch_folder)
    try:
        from app import backups

        backups.maybe_daily_backup_async(settings)
    except Exception:
        log.exception("Falha ao agendar backup diário de inicialização (operação não afetada).")
    try:
        from app import history

        history.schedule_daily_cleanup(settings)
    except Exception:
        log.exception("Falha ao agendar limpeza diária do histórico (operação não afetada).")
    if settings.auto_launch:
        try:
            from app.processing import schedule_auto_launch_pending

            schedule_auto_launch_pending()
            schedule_startup_scan(settings.watch_folder)
        except Exception:
            log.exception("Falha ao agendar varreduras automáticas (operação não afetada).")
    yield
    stop_watcher()


app = FastAPI(title="Lançamento de Editais — Google Sheets", lifespan=lifespan)


@app.get("/")
def home():
    return FileResponse(TEMPLATE)


@app.get("/static/logo-horizontal.png")
def logo_horizontal():
    return _asset("logo-horizontal.png")


@app.get("/static/logo-shield.png")
def logo_shield():
    return _asset("logo-shield.png")


@app.get("/favicon.ico")
def favicon():
    return _asset("logo-shield.png")


@app.get("/api/health")
def health():
    s = get_settings()
    backup_info = None
    try:
        from app.backups import default_backup_root, last_backup_info

        backup_info = last_backup_info(default_backup_root(s))
    except Exception:
        backup_info = None
    return {
        "ok": True,
        "gemini_configured": s.gemini_configured,
        "gemini_model": s.gemini_model,
        "sheets_credentials_exist": s.sheets_credentials_exist,
        "google_sheet_id": s.google_sheet_id,
        "watch_folder": str(s.watch_folder),
        "watch_folder_exists": s.watch_folder.exists(),
        "auto_launch": s.auto_launch,
        "auto_mode": s.auto_mode,
        "auto_min_confianca": s.auto_min_confianca,
        "spreadsheet_id": s.google_sheet_id,
        "confidence_threshold": s.confidence_threshold,
        "counts": db.count_by_status(),
        "last_backup": backup_info,
    }


@app.get("/api/config")
def config():
    s = get_settings()
    return {
        "fields": [{"key": k, "label": LABELS[k]} for k in FIELD_KEYS],
        "confidence_threshold": s.confidence_threshold,
        "auto_launch": s.auto_launch,
        "auto_mode": s.auto_mode,
        "auto_min_confianca": s.auto_min_confianca,
        "spreadsheet_id": s.google_sheet_id,
        "watch_folder": str(s.watch_folder),
        "gemini_configured": s.gemini_configured,
        "sheets_credentials_exist": s.sheets_credentials_exist,
        "google_sheet_id": s.google_sheet_id,
        "google_sheet_gid": s.google_sheet_gid,
    }


@app.get("/api/sheets/headers")
def sheets_headers():
    from app.sheets_client import SheetsNotConfigured, get_headers, header_mapping

    s = get_settings()
    try:
        headers = get_headers(s)
    except SheetsNotConfigured as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"Falha ao acessar o Google Sheets: {exc}")
    mapping, unknown = header_mapping(headers)
    return {"headers": headers,
            "mapped": {headers[i]: k for i, k in mapping.items()},
            "unknown": unknown}


@app.get("/api/stats")
def stats():
    return build_stats(db.list_items(limit=10000))


@app.get("/api/watch/pending")
def watch_pending():
    s = get_settings()
    if not s.watch_folder.exists():
        return {"pending": 0, "considered": 0, "skipped_annex": 0, "skipped": 0,
                "exists": False, "watch_folder": str(s.watch_folder)}
    known = {i["file_hash"] for i in db.list_items(limit=10000)}
    return {**count_pending(s.watch_folder, known), "exists": True,
            "watch_folder": str(s.watch_folder)}


@app.get("/api/items")
def items(status: str | None = None, limit: int = 200):
    return db.list_items(status=status, limit=limit)


@app.get("/api/items/{item_id}")
def item(item_id: int):
    found = db.get_item(item_id)
    if not found:
        raise HTTPException(404, "Item não encontrado.")
    return found


def _safe_name(name: str) -> str:
    base = Path(name).name
    return re.sub(r"[\\/:*?\"<>|]+", "-", base).strip() or "edital"


@app.post("/api/upload")
async def upload(background_tasks: BackgroundTasks, files: list[UploadFile] = File(...)):
    settings = get_settings()
    settings.ensure_dirs()
    created, duplicates, rejected = [], [], []
    for f in files:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in SUPPORTED_EXTS:
            rejected.append({"filename": f.filename, "reason": f"Formato não suportado: {ext or '(sem extensão)'}"})
            continue
        tmp = settings.uploads_dir / f".tmp-{abs(hash((f.filename, id(f))))}"
        with open(tmp, "wb") as out:
            shutil.copyfileobj(f.file, out)
        file_hash = sha256_of(tmp)
        existing = db.get_by_hash(file_hash)
        if existing:
            tmp.unlink(missing_ok=True)
            duplicates.append({"id": existing["id"], "filename": f.filename,
                                "status": existing["status"], "reason": "Arquivo idêntico já recebido (hash)."})
            continue
        from app import history

        hist = history.find_by_hash_or_name(settings, file_hash, f.filename)
        if hist:
            tmp.unlink(missing_ok=True)
            duplicates.append({"id": hist.get("id"), "filename": f.filename, "status": "launched",
                                "reason": "Arquivo já lançado (consta no histórico)."})
            continue
        stored = settings.uploads_dir / f"{file_hash[:16]}-{_safe_name(f.filename)}"
        tmp.replace(stored)
        item_id, _created = db.create_item(file_hash, f.filename, "upload", stored)
        background_tasks.add_task(process_item, item_id)
        created.append({"id": item_id, "filename": f.filename})
    return {"created": created, "duplicates": duplicates, "rejected": rejected}


@app.post("/api/scan")
def scan():
    s = get_settings()
    if not s.watch_folder.exists():
        raise HTTPException(404, f"Pasta vigiada não encontrada: {s.watch_folder}")
    return scan_folder(s.watch_folder)


@app.patch("/api/items/{item_id}")
def patch_item(item_id: int, payload: dict):
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item não encontrado.")
    if item["status"] == "launched":
        raise HTTPException(409, "Item já lançado: edite diretamente na planilha.")
    data = dict(item["data"])
    for key in FIELD_KEYS:
        if key in payload:
            data[key] = payload[key]
    for key in ("comentario", "observacao_operacional"):
        if key in payload:
            data[key] = payload[key]
    preserve_obs = "observacoes" in payload
    clean, alerts, flags = validate_and_normalize(
        data, item["confidence"], item["flags"],
        confidence_threshold=get_settings().confidence_threshold,
        preserve_observacoes=preserve_obs,
        preserve_comentario="comentario" in payload,
        extra_alerts=[a for a in item["alerts"] if a.startswith(("Falha no Gemini", "GEMINI_API_KEY", "Extração sem IA", "ZIP"))])
    for ancillary in ("paginas_total", "evidencia_paginas", "tentativas_extracao"):
        if ancillary in (item.get("flags") or {}):
            flags[ancillary] = item["flags"][ancillary]
    db.update_item(item_id, data=clean, alerts=alerts, flags=flags,
                   status="needs_review" if flags["force_review"] else item["status"])
    return db.get_item(item_id)


@app.patch("/api/items/{item_id}/annotations")
def patch_annotations(item_id: int, payload: dict):
    """Anotações do painel (Comentário + observação operacional): ficam só no
    banco local, nunca vão à planilha — editáveis inclusive após o lançamento."""
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item não encontrado.")
    if item["status"] == "discarded":
        raise HTTPException(409, "Item descartado não recebe anotações.")
    data = dict(item["data"] or {})
    if "comentario" in payload:
        data["comentario"] = str(payload["comentario"] or "")[:500]
    if "observacao_operacional" in payload:
        data["observacao_operacional"] = str(payload["observacao_operacional"] or "")[:1000]
    db.update_item(item_id, data=data)
    return db.get_item(item_id)


@app.get("/api/history")
def get_history(period: str = "tudo", q: str = ""):
    from app import history

    s = get_settings()
    try:
        history.backfill_history(s)
    except Exception:
        log.exception("Backfill do histórico falhou (seguindo com os arquivos existentes).")
    return history.read_history(s, period=period, query=q)


@app.post("/api/history/delete")
def delete_history(payload: dict):
    """Exclui registros SOMENTE do histórico do sistema (JSONL + marca no banco).
    A planilha do Google não é alterada. Backup completo é feito antes."""
    from app import backups, history

    ids = payload.get("ids") or []
    if not ids:
        raise HTTPException(400, "Nenhum item selecionado.")
    s = get_settings()
    try:
        backups.run_full_backup(s, trigger="pre-exclusao-historico")
    except Exception as exc:
        raise HTTPException(503, f"Backup pré-exclusão falhou ({exc}); nada foi excluído.")
    removed = history.delete_history_records(ids, s)
    return {"deleted": removed}


@app.post("/api/items/{item_id}/launch")
def launch(item_id: int):
    from app.sheets_client import SheetsNotConfigured

    try:
        row = launch_item(item_id)
    except DuplicateLaunchError as exc:
        raise HTTPException(409, str(exc))
    except SheetsNotConfigured as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"Falha ao gravar na planilha: {exc}")
    return {"id": item_id, "sheet_row": row, "status": "launched"}


@app.post("/api/items/{item_id}/reprocess")
def reprocess(item_id: int, background_tasks: BackgroundTasks):
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item não encontrado.")
    if item["status"] == "launched":
        raise HTTPException(409, "Item já lançado não pode ser reprocessado (evita duplicar na planilha).")
    db.update_item(item_id, status="queued", error="")
    background_tasks.add_task(process_item, item_id)
    return {"id": item_id, "status": "queued"}


@app.post("/api/items/{item_id}/discard")
def discard(item_id: int):
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item não encontrado.")
    if item["status"] == "launched":
        raise HTTPException(409, "Item já lançado não pode ser descartado.")
    db.update_item(item_id, status="discarded")
    return {"id": item_id, "status": "discarded"}
