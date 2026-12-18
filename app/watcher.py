"""Vigia a pasta local com watchdog. Se a pasta do Drive for sincronizada
neste PC (Drive para Desktop), aponte WATCH_FOLDER para ela: editar um arquivo
lá é editar aqui — nenhum código muda (recomendação aplicada)."""
import logging
import threading
import time
from pathlib import Path

from app.extractors import SUPPORTED_EXTS, is_obvious_annex, sha256_of

log = logging.getLogger("editais.watcher")
_observer = None


def _stable(path: Path, tries: int = 6, wait: float = 0.6) -> bool:
    try:
        size = path.stat().st_size
    except OSError:
        return False
    for _ in range(tries):
        time.sleep(wait)
        try:
            new = path.stat().st_size
        except OSError:
            return False
        if new == size and size > 0:
            return True
        size = new
    return True


def schedule_path(path: Path, source: str = "watcher") -> None:
    def run():
        if not _stable(path):
            return
        from app.processing import process_in_background, register_file

        try:
            item_id, created = register_file(path, source)
            if created:
                log.info("Novo edital na pasta vigiada: %s", path.name)
                process_in_background(item_id)
        except Exception as exc:
            log.warning("Falha ao registrar %s: %s", path, exc)

    threading.Thread(target=run, daemon=True).start()


def start_watcher(folder: Path):
    global _observer
    if _observer is not None:
        return _observer
    if not folder.exists():
        log.warning("Pasta vigiada não existe (ainda): %s", folder)
        return None
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    class Handler(FileSystemEventHandler):
        def _handle(self, dest):
            p = Path(dest)
            if p.suffix.lower() not in SUPPORTED_EXTS:
                return
            if p.name.startswith(("~$", ".")) or p.suffix.lower() in (".tmp", ".crdownload", ".part"):
                return
            schedule_path(p, source="watcher")

        def on_created(self, event):
            if not event.is_directory:
                self._handle(event.src_path)

        def on_moved(self, event):
            if not event.is_directory:
                self._handle(event.dest_path)

    _observer = Observer()
    _observer.schedule(Handler(), str(folder), recursive=True)
    _observer.daemon = True
    _observer.start()
    log.info("Vigiando pasta: %s", folder)
    return _observer


def stop_watcher() -> None:
    global _observer
    if _observer is not None:
        _observer.stop()
        _observer.join(timeout=3)
        _observer = None


def count_pending(folder: Path, known_hashes: set) -> dict:
    """Quantos editais ainda não recebidos estão na pasta (selo 'N novos').
    Mesmos critérios da varredura: ignora anexos óbvios e .xlsx."""
    result = {"pending": 0, "considered": 0, "skipped_annex": 0, "skipped": 0}
    if not folder.exists():
        return result
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".xlsx" or path.suffix.lower() not in SUPPORTED_EXTS:
            result["skipped"] += 1
            continue
        if is_obvious_annex(path.name):
            result["skipped_annex"] += 1
            continue
        result["considered"] += 1
        try:
            if sha256_of(path) not in known_hashes:
                result["pending"] += 1
        except OSError:
            result["skipped"] += 1
    return result


def schedule_startup_scan(folder: Path) -> None:
    """Ao subir o servidor, varre a pasta uma vez: arquivos que chegaram com o
    servidor desligado são registrados e processados sozinhos."""
    def run():
        time.sleep(2)
        try:
            if folder.exists():
                result = scan_folder(folder)
                log.info("Varredura inicial da pasta vigiada: %s", result)
        except Exception:
            log.exception("Varredura inicial da pasta vigiada falhou.")

    threading.Thread(target=run, daemon=True).start()


def scan_folder(folder: Path) -> dict:
    """Varre a pasta EXISTENTE (botão 'Ler pasta vigiada'): registra só o que
    ainda não está no banco, pula anexos óbvios e .xlsx (planilha de custos
    não é edital). Nada é processado em silêncio na primeira subida do servidor."""
    from app.processing import process_in_background, register_file

    result = {"queued": 0, "duplicates": 0, "skipped_annex": 0, "skipped": 0}
    if not folder.exists():
        return result
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTS:
            if path.is_file() and path.suffix.lower() == ".xlsx":
                result["skipped"] += 1
            continue
        if is_obvious_annex(path.name):
            result["skipped_annex"] += 1
            continue
        try:
            item_id, created = register_file(path, "scan")
        except Exception:
            result["skipped"] += 1
            continue
        if created:
            result["queued"] += 1
            process_in_background(item_id)
        else:
            result["duplicates"] += 1
    return result
