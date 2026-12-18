"""Leitura de PDF/Word/ZIP/imagem. PDF escaneado ou imagem -> visão do Gemini
(recomendação aplicada: OCR/Tesseract só se o volume de escaneados crescer)."""
import hashlib
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_EXTS = {".pdf", ".docx", ".doc", ".zip", ".jpg", ".jpeg", ".png"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
# Termos típicos de ANEXO (não são o edital principal) — usados para pular
# arquivos na varredura da pasta e para ranquear candidatos dentro de ZIPs.
ANNEX_TERMS = [
    "anexo", "modelo de declara", "modelo de proposta", "proposta comercial",
    "planilha de custos", "composicao de custos", "composição de custos",
    "planilha de composicao", "memoria de calculo", "memória de cálculo",
    "carta proposta", "declaracao", "declaração",
]
MAIN_TERMS = ["edital", "pregao", "pregão", "completo", "publicacao", "publicação"]


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_obvious_annex(filename: str) -> bool:
    low = filename.lower()
    return any(term in low for term in ANNEX_TERMS)


def edital_score(filename: str) -> int:
    low = filename.lower()
    score = 0
    if "edital" in low:
        score += 3
    if "pregao" in low or "pregão" in low:
        score += 2
    if "completo" in low:
        score += 2
    if "publica" in low:
        score += 1
    if is_obvious_annex(filename):
        score -= 5
    if "planilha" in low or "custos" in low or "proposta" in low or "modelo" in low:
        score -= 3
    return score


class UnsupportedFormatError(Exception):
    pass


@dataclass
class TextResult:
    text: str = ""
    method: str = ""
    needs_vision: bool = False
    extra_alerts: list = field(default_factory=list)
    pages_total: int | None = None
    page_texts: list = field(default_factory=list)


def extract_text(path: Path) -> TextResult:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        return TextResult(text="", method="imagem", needs_vision=True, pages_total=1, page_texts=[])
    if ext == ".pdf":
        import pymupdf  # PyMuPDF (nome atual; 'fitz' emite FutureWarning)

        parts = []
        with pymupdf.open(path) as doc:
            for page in doc:
                parts.append(page.get_text())
        # Marcadores de página permitem à IA (e ao regex) saber de onde veio o trecho.
        text = "\n".join(f"<<<PAGINA {i + 1}>>>\n{p}" for i, p in enumerate(parts)).strip()
        if len(re.sub(r"\s+", "", "".join(parts))) < 200:
            return TextResult(text=text, method="pdf-escaneado", needs_vision=True,
                              pages_total=len(parts), page_texts=parts)
        return TextResult(text=text, method="pdf", pages_total=len(parts), page_texts=parts)
    if ext == ".docx":
        from docx import Document

        doc = Document(str(path))
        chunks = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    chunks.append(" | ".join(cells))
        # python-docx não expõe contagem de páginas confiável: fica None.
        return TextResult(text="\n".join(chunks), method="docx", pages_total=None, page_texts=[])
    if ext == ".doc":
        raise UnsupportedFormatError(
            ".doc antigo não é lido diretamente: converta para PDF/DOCX "
            "(Word/LibreOffice) e reenvie. Suporte automático a .doc fica para a fase de robustez.")
    raise UnsupportedFormatError(f"Formato não suportado: {ext or '(sem extensão)'}")


def extract_zip(zip_path: Path, dest_dir: Path) -> list[Path]:
    """Abre ZIP com proteção contra zip-slip. ZIP com senha falha com aviso claro."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for name in zf.namelist():
                if name.endswith("/") or "__MACOSX" in name:
                    continue
                if Path(name).suffix.lower() not in SUPPORTED_EXTS - {".zip"}:
                    continue
                target = (dest_dir / Path(name).name).resolve()
                if dest_dir.resolve() not in target.parents and target != dest_dir.resolve():
                    continue
                data = zf.read(name)
                target.write_bytes(data)
                extracted.append(target)
    except RuntimeError as exc:
        raise UnsupportedFormatError(
            f"Não foi possível abrir o ZIP ({exc}). Se estiver protegido por senha, "
            "extraia manualmente e envie só o edital.") from exc
    return extracted


_KEYWORDS = [
    "sessão pública", "data da sessão", "abertura das propostas", "valor estimado",
    "valor mensal", "valor global", "objeto", "uasg", "processo administrativo",
    "vigência", "modo de disputa", "preço estimado", "orçamento estimado",
    "pregão eletrônico", "local de execução", "local de prestação",
    "postos", "unidades", "quantitativo",
]


def select_excerpts(text: str, max_chars: int = 45000) -> str:
    """Envia ao Gemini só os trechos relevantes (preâmbulo + janelas por palavra-chave),
    como previsto no plano para economizar tokens."""
    if len(text) <= max_chars:
        return text
    segments = [(0, min(len(text), 12000))]
    low = text.lower()
    for kw in _KEYWORDS:
        start = 0
        for _ in range(3):
            idx = low.find(kw, start)
            if idx < 0:
                break
            segments.append((max(0, idx - 1000), min(len(text), idx + len(kw) + 1200)))
            start = idx + len(kw)
    segments.sort()
    merged = []
    for a, b in segments:
        if merged and a <= merged[-1][1] + 200:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out, used = [], 0
    for a, b in merged:
        chunk = text[a:b]
        if used and used + len(chunk) > max_chars:
            chunk = chunk[: max(0, max_chars - used)]
        out.append(chunk)
        used += len(chunk) + 30
        if used >= max_chars:
            break
    return "\n[...trecho omitido...]\n".join(out)[:max_chars]
