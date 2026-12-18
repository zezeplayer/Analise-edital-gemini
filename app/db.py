import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.validators import duplicate_key


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@contextmanager
def connect():
    get_settings().ensure_dirs()
    conn = sqlite3.connect(get_settings().db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_hash TEXT UNIQUE NOT NULL,
                filename TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'upload',
                stored_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued',
                data_json TEXT NOT NULL DEFAULT '{}',
                confidence_json TEXT NOT NULL DEFAULT '{}',
                evidence_json TEXT NOT NULL DEFAULT '{}',
                flags_json TEXT NOT NULL DEFAULT '{}',
                alerts_json TEXT NOT NULL DEFAULT '[]',
                extraction_source TEXT NOT NULL DEFAULT '',
                sheet_row INTEGER,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                launched_at TEXT NOT NULL DEFAULT '',
                launch_type TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_items_status ON items(status)")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(items)")}
        if "launch_type" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN launch_type TEXT NOT NULL DEFAULT ''")


def _row_to_item(row) -> dict:
    item = dict(row)
    for field, default in (("data_json", {}), ("confidence_json", {}), ("evidence_json", {}),
                           ("flags_json", {}), ("alerts_json", [])):
        raw = item.pop(field, None)
        try:
            item[field[:-5]] = json.loads(raw) if raw else default
        except Exception:
            item[field[:-5]] = default
    return item


def create_item(file_hash: str, filename: str, source: str, stored_path) -> tuple[int, bool]:
    """Retorna (id, criado). Se o hash já existir, devolve o item existente."""
    existing = get_by_hash(file_hash)
    if existing:
        return existing["id"], False
    ts = now_iso()
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO items (file_hash, filename, source, stored_path, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                (file_hash, filename, source, str(stored_path), ts, ts),
            )
            return cur.lastrowid, True
    except sqlite3.IntegrityError:
        # Corrida entre varredura inicial e o vigia ao registrar o mesmo arquivo.
        existing = get_by_hash(file_hash)
        if existing:
            return existing["id"], False
        raise


def get_by_hash(file_hash: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM items WHERE file_hash = ?", (file_hash,)).fetchone()
    return _row_to_item(row) if row else None


def get_item(item_id: int):
    with connect() as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_item(row) if row else None


def list_items(status: str | None = None, limit: int = 200) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM items WHERE status = ? ORDER BY id DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM items ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_row_to_item(r) for r in rows]


def count_by_status() -> dict:
    with connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) c FROM items GROUP BY status").fetchall()
    return {r["status"]: r["c"] for r in rows}


def update_item(item_id: int, *, status=None, data=None, confidence=None, evidence=None,
                flags=None, alerts=None, extraction_source=None, sheet_row=None,
                error=None, launched_at=None, launch_type=None) -> None:
    sets, params = [], []
    mapping = [("status", status), ("extraction_source", extraction_source),
               ("sheet_row", sheet_row), ("error", error), ("launched_at", launched_at),
               ("launch_type", launch_type)]
    for col, val in mapping:
        if val is not None:
            sets.append(f"{col} = ?")
            params.append(val)
    for col, val in (("data_json", data), ("confidence_json", confidence),
                     ("evidence_json", evidence), ("flags_json", flags), ("alerts_json", alerts)):
        if val is not None:
            sets.append(f"{col} = ?")
            params.append(json.dumps(val, ensure_ascii=False))
    sets.append("updated_at = ?")
    params.append(now_iso())
    params.append(item_id)
    with connect() as conn:
        conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE id = ?", params)


def shift_launched_rows(from_row: int, delta: int) -> None:
    """Inserções no meio da planilha deslocam as linhas abaixo: acerta o
    sheet_row guardado dos itens já lançados a partir de from_row."""
    if delta <= 0:
        return
    with connect() as conn:
        conn.execute(
            "UPDATE items SET sheet_row = sheet_row + ? WHERE status = 'launched' AND sheet_row >= ?",
            (delta, from_row))


def find_duplicate(orgao, num_pregao, exclude_id: int | None = None):
    """Mesma chave Pregão+Órgão em outro item já lançado ou em revisão."""
    key = duplicate_key(orgao, num_pregao)
    if not key:
        return None
    for item in list_items(limit=1000):
        if item["id"] == exclude_id or item["status"] in ("discarded", "error"):
            continue
        other = duplicate_key(item["data"].get("orgao"), item["data"].get("num_pregao"))
        if other and other == key:
            return item
    return None
