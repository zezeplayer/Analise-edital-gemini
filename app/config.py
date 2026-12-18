from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(value: str, default: bool = False) -> bool:
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() in ("1", "true", "sim", "yes", "on")


def parse_auto_mode(raw) -> str:
    """AUTO_LAUNCH: true/always/clean = automático COM CRITÉRIOS (Parte 1.7 do
    pedido novo: confiança geral >= AUTO_MIN_CONFIANCA, conta mensal×meses,
    data futura, sem duplicidade pregão+código, obrigatórios preenchidos);
    qualquer outro/False = manual (revisão)."""
    v = str(raw or "").strip().lower()
    if v in ("always", "force", "sempre", "true", "1", "sim", "yes", "on",
             "clean", "limpo", "guarded", "auto"):
        return "guarded"
    return "off"


def resolve_sheet_id(env, default: str = "") -> str:
    """SPREADSHEET_ID (se presente, mesmo vazia) tem precedência sobre
    GOOGLE_SHEET_ID — permite apontar a instância de teste para uma CÓPIA da
    planilha (ou para nenhuma, com valor vazio) sem tocar na real."""
    if env is not None and "SPREADSHEET_ID" in env:
        return str(env.get("SPREADSHEET_ID") or "").strip()
    return str((env or {}).get("GOOGLE_SHEET_ID") or default).strip() or default


@dataclass
class Settings:
    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    uploads_dir: Path = BASE_DIR / "data" / "uploads"
    extracted_dir: Path = BASE_DIR / "data" / "extracted"
    watch_folder: Path = Path(r"C:\Users\comercial001\Desktop\03 - PREGÕES 2027")
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    google_sheet_id: str = "1amACYLP3vUIz-QDb5ODXMfQ9EEgcG9DeDTXUxhK4lA0"
    google_sheet_gid: int | None = 1103361643
    google_sheet_tab_title: str = ""
    google_sheet_header_row: int = 1
    google_service_account_json: Path = BASE_DIR / "credentials.json"
    # Padrão do código: manual. AUTO_LAUNCH=true/always/clean = automático com
    # critérios (ver parse_auto_mode); AUTO_MIN_CONFIANCA é o limite (%) da
    # confiança geral exigida para lançar sozinho.
    auto_launch: bool = False
    auto_mode: str = "off"
    auto_min_confianca: float = 95.0
    confidence_threshold: float = 0.75

    @property
    def spreadsheet_id(self) -> str:
        return self.google_sheet_id

    @property
    def db_path(self) -> Path:
        return self.data_dir / "editais.db"

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.strip())

    @property
    def sheets_credentials_exist(self) -> bool:
        return self.google_service_account_json.exists()

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.uploads_dir, self.extracted_dir):
            p.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    import os

    s = Settings()
    data_dir = os.getenv("DATA_DIR", "").strip()
    if data_dir:
        s.data_dir = Path(data_dir)
        s.uploads_dir = s.data_dir / "uploads"
        s.extracted_dir = s.data_dir / "extracted"
    watch = os.getenv("WATCH_FOLDER", "").strip()
    if watch:
        s.watch_folder = Path(watch)
    s.gemini_api_key = os.getenv("GEMINI_API_KEY", "") or ""
    s.gemini_model = os.getenv("GEMINI_MODEL", s.gemini_model) or s.gemini_model
    s.google_sheet_id = resolve_sheet_id(os.environ, s.google_sheet_id)
    gid = os.getenv("GOOGLE_SHEET_GID", "").strip()
    if gid:
        try:
            s.google_sheet_gid = int(gid)
        except ValueError:
            s.google_sheet_gid = None
    s.google_sheet_tab_title = os.getenv("GOOGLE_SHEET_TAB_TITLE", "") or ""
    try:
        s.google_sheet_header_row = int(os.getenv("GOOGLE_SHEET_HEADER_ROW", "1") or "1")
    except ValueError:
        s.google_sheet_header_row = 1
    cred = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if cred:
        p = Path(cred)
        s.google_service_account_json = p if p.is_absolute() else BASE_DIR / p
    s.auto_mode = parse_auto_mode(os.getenv("AUTO_LAUNCH", ""))
    s.auto_launch = s.auto_mode != "off"
    try:
        s.auto_min_confianca = max(0.0, min(100.0, float(os.getenv("AUTO_MIN_CONFIANCA", "95") or "95")))
    except ValueError:
        s.auto_min_confianca = 95.0
    try:
        s.confidence_threshold = float(os.getenv("CONFIDENCE_THRESHOLD", "0.75"))
    except ValueError:
        s.confidence_threshold = 0.75
    return s
