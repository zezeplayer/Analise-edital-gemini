"""Central de backups da operação.

Fica FORA da pasta do projeto, na pasta irmã '<projeto>-backups' (derive do
nome atual do projeto — renomear a pasta do projeto move este padrão junto):
  01-banco-de-dados/      cópias datadas do SQLite (editais_AAAAMMDD_HHMMSS.db)
  02-planilha/            exportações CSV da aba + metadados JSON
  03-configuracao/        .env e credentials.json em SEGREDOS-RESTRITO/ (ACL do usuário)
  04-arquivos-uploads/    ZIPs dos editais recebidos (data/uploads)
  05-codigo/              ZIP do código-fonte (sem .venv, dados e segredos)
  06-manifestos/          manifesto de cada rodada: arquivos, tamanhos e SHA-256
  07-historico/           ZIPs dos arquivos mensais do histórico (historico/*.jsonl)

Automático: na subida do servidor (se ainda não houve backup hoje) e ao final
de cada lançamento bem-sucedido (banco + planilha). Manual completo:
scripts\\backup.ps1. Falha de backup NUNCA derruba o lançamento — só é logada.
"""
import csv
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import subprocess
import threading
import zipfile
from datetime import datetime
from pathlib import Path

log = logging.getLogger("editais.backup")
_BACKUP_LOCK = threading.Lock()

SUBDIRS = [
    "01-banco-de-dados",
    "02-planilha",
    "03-configuracao",
    "04-arquivos-uploads",
    "05-codigo",
    "06-manifestos",
    "07-historico",
]
SECRETS_DIRNAME = Path("03-configuracao") / "SEGREDOS-RESTRITO"

LEA_ME_TEXT = """# Backups — projeto-IA (lançamento de editais)

Raiz oficial dos backups de tudo o que a operação produz. Fica fora da pasta do
projeto, para sobreviver a uma troca acidental dela.

| Pasta | Conteúdo | Retenção |
|---|---|---|
| 01-banco-de-dados | `editais_AAAAMMDD_HHMMSS.db` (SQLite via API de backup) | últimos 30 |
| 02-planilha | `planilha_AAAAMMDD_HHMMSS.csv` (aba inteira) + `.json` de metadados | últimos 30 |
| 03-configuracao/SEGREDOS-RESTRITO | cópias atuais de `.env` e `credentials.json` | só a cópia mais recente |
| 04-arquivos-uploads | `uploads_AAAAMMDD_HHMMSS.zip` (editais recebidos) | últimos 10 |
| 05-codigo | `codigo_AAAAMMDD_HHMMSS.zip` (fonte, sem .venv/dados/segredos) | últimos 10 |
| 06-manifestos | `manifesto_AAAAMMDD_HHMMSS.json` (arquivos, tamanhos, SHA-256 da rodada) | histórico |
| 07-historico | `historico_AAAAMMDD_HHMMSS.zip` (arquivos mensais `historico/AAAA-MM.jsonl`) | últimos 10 |

## O que roda sozinho
- Na subida do servidor: backup de banco + planilha, se ainda não houver um hoje.
- Após cada lançamento bem-sucedido na planilha: backup de banco + planilha.
- Manual completo (inclui código e uploads): `powershell -ExecutionPolicy Bypass -File scripts\\backup.ps1` na pasta do projeto.

## Restaurar (resumo)
1. Pare o servidor (`Ctrl+C` na janela dele).
2. Banco: copie a cópia desejada de `01-banco-de-dados` para `data\\editais.db` na pasta do projeto.
3. Configuração: copie `.env`/`credentials.json` de `SEGREDOS-RESTRITO` para a raiz do projeto.
4. Planilha: o CSV de `02-planilha` é a fotografia histórica da aba (para voltar uma linha ao Google Sheets, importe o CSV pela interface do Sheets).
5. Código/uploads: descompacte o ZIP desejado.
6. Histórico: descompacte o ZIP de `07-historico` para a pasta `historico` do projeto (o servidor também regenera o arquivo a partir do banco, exceto registros excluídos).
7. Confira o SHA-256 do arquivo no manifesto correspondente antes de confiar nele.
8. Suba o servidor com `scripts\\iniciar.ps1` e abra http://127.0.0.1:8000.

## SEGREDOS — cuidado
A pasta `SEGREDOS-RESTRITO` contém a chave do Gemini e a chave da conta de
serviço do Google. Teve ACL restrita ao seu usuário na criação, mas trate-a
como a informação mais sensível da operação: não copie para pendrive/nuvem
sem critério e nunca compartilhe o conteúdo.
"""


def last_backup_info(root: Path) -> dict | None:
    """Lê ULTIMO_BACKUP.txt: {'ultimo_backup_em': iso, 'manifesto': nome} ou None."""
    try:
        line = (Path(root) / "ULTIMO_BACKUP.txt").read_text(encoding="utf-8").strip().splitlines()[0]
        parts = [p.strip() for p in line.split("|")]
        manifesto = next((p.removeprefix("manifesto=") for p in parts if p.startswith("manifesto=")), "")
        return {"ultimo_backup_em": parts[0], "manifesto": manifesto}
    except Exception:
        return None


def default_backup_root(settings) -> Path:
    base = Path(settings.base_dir)
    return base.parent / f"{base.name}-backups"


def stamp_now() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S%f")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_backup_dirs(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name in SUBDIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    guide = root / "LEA-ME.md"
    if not guide.exists():
        guide.write_text(LEA_ME_TEXT, encoding="utf-8")
    return root


def prune(folder: Path, pattern: str, keep: int) -> list[Path]:
    files = sorted(folder.glob(pattern)) if folder.exists() else []
    removed = files[:-keep] if keep > 0 else files
    for f in removed:
        f.unlink(missing_ok=True)
    return removed


def write_manifest(root: Path, stamp: str, trigger: str, artifacts: list[Path], extra: dict | None = None) -> Path:
    info = []
    for p in artifacts:
        if p and Path(p).exists():
            try:
                rel = str(Path(p).relative_to(root))
            except ValueError:
                rel = str(p)
            info.append({"arquivo": rel, "bytes": Path(p).stat().st_size, "sha256": sha256_file(Path(p))})
    manifest = {
        "gerado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "trigger": trigger,
        "raiz_backup": str(root),
        "artefatos": info,
        **(extra or {}),
    }
    path = root / "06-manifestos" / f"manifesto_{stamp}.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "ULTIMO_BACKUP.txt").write_text(
        f"{manifest['gerado_em']} | trigger={trigger} | manifesto={path.name} | artefatos={len(info)}\n",
        encoding="utf-8")
    return path


def backup_database(db_path: Path, root: Path, stamp: str) -> Path:
    dest = root / "01-banco-de-dados" / f"editais_{stamp}.db"
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def _db_counts(db_path: Path) -> dict:
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = conn.execute("SELECT status, COUNT(*) FROM items GROUP BY status").fetchall()
            return {s: c for s, c in rows}
        finally:
            conn.close()
    except Exception:
        return {}


def backup_sheet(settings, root: Path, stamp: str) -> tuple[Path, dict]:
    from app.sheets_client import export_values

    values, headers, tab_title = export_values(settings)
    csv_path = root / "02-planilha" / f"planilha_{stamp}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        csv.writer(fh).writerows(values)
    meta = {
        "planilha_id": settings.google_sheet_id,
        "aba_titulo": tab_title,
        "gid": settings.google_sheet_gid,
        "linha_cabecalho": settings.google_sheet_header_row,
        "cabecalhos": headers,
        "linhas_total_exportadas": len(values),
        "exportado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    meta_path = csv_path.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return csv_path, {**meta, "_meta_path": str(meta_path)}


def _restrict_secrets_dir(folder: Path) -> str | None:
    """Garante acesso total (OI)(CI) ao SID do usuário atual, SEM remover a
    herança — remover a herança aqui já bloqueou o próprio dono quando o
    principal foi resolvido pelo nome curto. Verifica com arquivo-prova."""
    try:
        out = subprocess.run(["whoami", "/user"], capture_output=True, text=True, timeout=30).stdout
        m = re.search(r"S-1-[0-9\-]+", out or "")
        if not m:
            return "SID do usuário atual não identificado (whoami /user)."
        sid = m.group(0)
        result = subprocess.run(
            ["icacls", str(folder), "/grant:r", f"*{sid}:(OI)(CI)F"],
            capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            return (result.stderr or result.stdout).strip()[:200]
        probe = folder / ".acesso-teste.tmp"
        try:
            probe.write_bytes(b"ok")
            ok = probe.read_bytes() == b"ok"
            probe.unlink(missing_ok=True)
            return None if ok else "arquivo-prova com conteúdo inesperado."
        except Exception as exc:
            probe.unlink(missing_ok=True)
            return f"verificação de acesso falhou: {exc}"
    except Exception as exc:
        return str(exc)[:200]


def backup_secrets(project_dir: Path, root: Path) -> tuple[list[Path], list[str]]:
    dest_dir = root / SECRETS_DIRNAME
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied, warnings = [], []
    for name in (".env", "credentials.json"):
        src = Path(project_dir) / name
        if src.exists():
            dest = dest_dir / name
            shutil.copy2(src, dest)
            copied.append(dest)
    if copied:
        warn = _restrict_secrets_dir(dest_dir)
        if warn:
            warnings.append(f"ACL de SEGREDOS-RESTRITO não ajustada: {warn}")
    return copied, warnings


def backup_uploads(project_dir: Path, root: Path, stamp: str) -> Path | None:
    uploads = Path(project_dir) / "data" / "uploads"
    files = [p for p in sorted(uploads.glob("*")) if p.is_file()] if uploads.exists() else []
    if not files:
        return None
    dest = root / "04-arquivos-uploads" / f"uploads_{stamp}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    return dest


def backup_history(project_dir: Path, root: Path, stamp: str) -> Path | None:
    folder = Path(project_dir) / "historico"
    files = [p for p in sorted(folder.glob("*.jsonl")) if p.is_file()] if folder.exists() else []
    if not files:
        return None
    dest = root / "07-historico" / f"historico_{stamp}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    return dest


def backup_code(project_dir: Path, root: Path, stamp: str) -> Path:
    dest = root / "05-codigo" / f"codigo_{stamp}.zip"
    skip_dirs = {".venv", "__pycache__", "data", ".git", "historico"}
    skip_files = {".env", "credentials.json"}
    project_dir = Path(project_dir)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in _walk(project_dir):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for name in filenames:
                if name in skip_files or name.endswith((".pyc", ".pyo")):
                    continue
                full = Path(dirpath) / name
                zf.write(full, arcname=str(full.relative_to(project_dir)))
    return dest


def _walk(root: Path):
    import os

    for dirpath, dirnames, filenames in os.walk(root):
        yield dirpath, dirnames, filenames


def _prune_all(root: Path) -> None:
    prune(root / "01-banco-de-dados", "editais_*.db", 30)
    prune(root / "02-planilha", "planilha_*.csv", 30)
    prune(root / "02-planilha", "planilha_*.json", 30)
    prune(root / "04-arquivos-uploads", "uploads_*.zip", 10)
    prune(root / "05-codigo", "codigo_*.zip", 10)
    prune(root / "07-historico", "historico_*.zip", 10)


def run_data_backup(settings, trigger: str) -> Path:
    """Banco + planilha (o essencial, roda sozinho). Serializado por lock:
    lançamentos em sequência não geram backups concorrentes."""
    with _BACKUP_LOCK:
        return _run_data_backup_locked(settings, trigger)


def _run_data_backup_locked(settings, trigger: str) -> Path:
    root = ensure_backup_dirs(default_backup_root(settings))
    stamp = stamp_now()
    artifacts, extra = [], {"projeto": str(settings.base_dir)}
    if Path(settings.db_path).exists():
        artifacts.append(backup_database(Path(settings.db_path), root, stamp))
        extra["banco_counts"] = _db_counts(artifacts[-1])
    try:
        csv_path, meta = backup_sheet(settings, root, stamp)
        artifacts.append(csv_path)
        artifacts.append(Path(meta.pop("_meta_path")))
        extra["planilha"] = {k: meta[k] for k in ("aba_titulo", "linhas_total_exportadas") if k in meta}
    except Exception as exc:
        log.warning("Backup da planilha falhou (%s): %s", trigger, exc)
        extra["planilha_erro"] = f"{type(exc).__name__}: {exc}"
    manifest = write_manifest(root, stamp, trigger, artifacts, extra)
    _prune_all(root)
    log.info("Backup (%s) concluído: %s", trigger, manifest)
    return manifest


def run_full_backup(settings, trigger: str = "manual") -> Path:
    with _BACKUP_LOCK:
        return _run_full_backup_locked(settings, trigger)


def _run_full_backup_locked(settings, trigger: str = "manual") -> Path:
    root = ensure_backup_dirs(default_backup_root(settings))
    stamp = stamp_now()
    artifacts, extra = [], {"projeto": str(settings.base_dir)}
    if Path(settings.db_path).exists():
        artifacts.append(backup_database(Path(settings.db_path), root, stamp))
        extra["banco_counts"] = _db_counts(artifacts[-1])
    try:
        csv_path, meta = backup_sheet(settings, root, stamp)
        artifacts.append(csv_path)
        artifacts.append(Path(meta.pop("_meta_path")))
        extra["planilha"] = {k: meta[k] for k in ("aba_titulo", "linhas_total_exportadas") if k in meta}
    except Exception as exc:
        log.warning("Backup da planilha falhou (%s): %s", trigger, exc)
        extra["planilha_erro"] = f"{type(exc).__name__}: {exc}"
    secrets, warnings = backup_secrets(Path(settings.base_dir), root)
    artifacts.extend(secrets)
    if warnings:
        extra["avisos"] = warnings
    uploads_zip = backup_uploads(Path(settings.base_dir), root, stamp)
    if uploads_zip:
        artifacts.append(uploads_zip)
    historico_zip = backup_history(Path(settings.base_dir), root, stamp)
    if historico_zip:
        artifacts.append(historico_zip)
    artifacts.append(backup_code(Path(settings.base_dir), root, stamp))
    manifest = write_manifest(root, stamp, trigger, artifacts, extra)
    _prune_all(root)
    log.info("Backup completo (%s) concluído: %s", trigger, manifest)
    return manifest


def _run_safe(fn, settings, trigger: str) -> None:
    try:
        fn(settings, trigger)
    except Exception:
        log.exception("Backup automático falhou (trigger=%s) — operação principal não é afetada.", trigger)


def schedule_data_backup(settings, trigger: str) -> None:
    threading.Thread(target=_run_safe, args=(run_data_backup, settings, trigger), daemon=True).start()


def maybe_daily_backup_async(settings) -> None:
    def check():
        root = default_backup_root(settings)
        folder = root / "01-banco-de-dados"
        today = datetime.now().strftime("%Y%m%d")
        if folder.exists() and list(folder.glob(f"editais_{today}_*.db")):
            return
        _run_safe(run_data_backup, settings, "inicializacao-diaria")

    threading.Thread(target=check, daemon=True).start()
