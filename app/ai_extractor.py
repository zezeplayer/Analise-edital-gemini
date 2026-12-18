"""Extração com Gemini (provedor escolhido) em JSON estruturado, com fallback
por regex quando não há chave de API. O fallback marca confiança baixa em
tudo — a validação derruba esses itens para revisão (nunca lançamento direto).
Para PDF escaneado/imagem, o próprio PDF/imagem vai ao modelo multimodal.
"""
import json
import re
from pathlib import Path

from pydantic import BaseModel, Field

from app.extractors import TextResult, select_excerpts
from app.fields import FIELD_SPECS, LABELS
from app.validators import _postos_unidades


class _StrField(BaseModel):
    valor: str | None = None
    confianca: float = 0.0
    evidencia: str | None = None
    pagina: int | None = None


class _NumField(BaseModel):
    valor: float | None = None
    confianca: float = 0.0
    evidencia: str | None = None
    pagina: int | None = None


class _IntField(BaseModel):
    valor: int | None = None
    confianca: float = 0.0
    evidencia: str | None = None
    pagina: int | None = None


class _Flags(BaseModel):
    objeto_fora_escopo: bool = False
    orcamento_sigiloso: bool = False
    vistoria_obrigatoria: bool = False
    garantia_exigida: bool = False
    exclusividade_me_epp: bool = False


class ExtractionOut(BaseModel):
    data: _StrField = Field(default_factory=_StrField)
    horario: _StrField = Field(default_factory=_StrField)
    num_pregao: _StrField = Field(default_factory=_StrField)
    site: _StrField = Field(default_factory=_StrField)
    servicos: _StrField = Field(default_factory=_StrField)
    orgao: _StrField = Field(default_factory=_StrField)
    cod_processo: _StrField = Field(default_factory=_StrField)
    cidade_estado: _StrField = Field(default_factory=_StrField)
    observacoes: _StrField = Field(default_factory=_StrField)
    valor_mensal: _NumField = Field(default_factory=_NumField)
    meses: _IntField = Field(default_factory=_IntField)
    valor_global: _NumField = Field(default_factory=_NumField)
    tipo_disputa: _StrField = Field(default_factory=_StrField)
    flags: _Flags = Field(default_factory=_Flags)


def _build_prompt() -> str:
    lines = [
        "Você extrai campos estruturados de um edital de licitação brasileiro (serviços de Ar Condicionado, Cadeado/Fechadura, Playground, Academia, Portaria, Vigilância e Recepção).",
        "Regras gerais:",
        "- Nunca invente: campo não localizado -> valor nulo, confianca 0.",
        "- evidencia: trecho curto e literal do documento que sustenta o valor (máx. 200 caracteres).",
        "- pagina: número da página do documento onde o trecho aparece (use as marcas <<<PAGINA n>>> do texto; em PDF por visão, a página física). Se não der para saber, nulo.",
        "- confianca: 0 a 1, conservadora. Use menos de 0.75 quando houver dúvida ou ambiguidade.",
        "- Preencha flags com base nas cláusulas: objeto_fora_escopo (objeto não corresponde a nenhum dos serviços cadastrados: Ar Condicionado, Cadeado/Fechadura, Playground, Academia, Portaria, Vigilância, Recepção),",
        "  orcamento_sigiloso (valor/planilha sigilosa), vistoria_obrigatoria, garantia_exigida, exclusividade_me_epp.",
        "",
        "Campos:",
    ]
    for key, label, where, how in FIELD_SPECS:
        lines.append(f"- {key} ({label}) — onde está: {where}. {how}")
    return "\n".join(lines)


def _unpack(parsed: ExtractionOut):
    data, confidence, evidence, ev_pages = {}, {}, {}, {}
    for key, *_ in FIELD_SPECS:
        f = getattr(parsed, key)
        data[key] = f.valor
        try:
            confidence[key] = max(0.0, min(1.0, float(f.confianca or 0.0)))
        except (TypeError, ValueError):
            confidence[key] = 0.0
        evidence[key] = (f.evidencia or "").strip()[:300] or None
        try:
            if f.pagina:
                ev_pages[key] = int(f.pagina)
        except (TypeError, ValueError, AttributeError):
            pass
    flags = parsed.flags.model_dump() if hasattr(parsed.flags, "model_dump") else dict(parsed.flags)
    flags["evidencia_paginas"] = ev_pages
    return data, confidence, evidence, flags


def _gemini_call(contents, settings) -> ExtractionOut:
    import time

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ExtractionOut,
        temperature=0,
    )
    # Erros transitórios (503 "alta demanda", 429, 5xx) são comuns em modelo
    # flash-lite: tenta de novo com espera crescente antes de cair no regex.
    delays = (5, 15, 30)
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model=settings.gemini_model, contents=contents, config=config)
            break
        except Exception as exc:
            code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(delays[attempt])
                continue
            raise
    if getattr(resp, "parsed", None) is not None:
        return resp.parsed
    return ExtractionOut.model_validate(json.loads(resp.text))


def extract_with_gemini(text: str, settings) -> tuple[dict, dict, dict, dict]:
    excerpt = select_excerpts(text)
    parsed = _gemini_call([_build_prompt(), f"\n\n--- EDITAL ---\n{excerpt}"], settings)
    return _unpack(parsed)


_MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def extract_with_gemini_vision(path: Path, settings) -> tuple[dict, dict, dict, dict]:
    from google.genai import types

    raw = path.read_bytes()
    if len(raw) > 18 * 1024 * 1024:
        raise ValueError("Arquivo maior que 18 MB para envio por visão; envie um PDF com texto ou divida o arquivo.")
    mime = _MIME.get(path.suffix.lower(), "application/pdf")
    part = types.Part(inline_data=types.Blob(mime_type=mime, data=raw))
    parsed = _gemini_call([_build_prompt(), "O documento anexo é o edital (possivelmente escaneado). Extraia os campos dele.", part], settings)
    return _unpack(parsed)


# ---------------- Fallback por regex (sem chave de API: sempre revisão) ----------------

def _snippet(text: str, start: int, end: int) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - 60): end + 60]).strip()[:220]


def extract_regex(text: str, filename_hint: str = "", page_texts=None) -> tuple[dict, dict, dict, dict]:
    data = {k: None for k, *_ in FIELD_SPECS}
    conf = {k: 0.0 for k, *_ in FIELD_SPECS}
    ev = {k: None for k, *_ in FIELD_SPECS}
    ev_pages: dict = {}
    flags = {"objeto_fora_escopo": False, "orcamento_sigiloso": False,
             "vistoria_obrigatoria": False, "garantia_exigida": False,
             "exclusividade_me_epp": False, "evidencia_paginas": ev_pages}
    hay = text or ""
    low = hay.lower()

    def put(key, value, start, end, c=0.6, source_text=None):
        data[key] = value
        conf[key] = c
        ev[key] = _snippet(source_text or hay, start, end)
        if page_texts and source_text is None:
            needle = str(value).strip().lower()
            if len(needle) >= 3:
                for i, pt in enumerate(page_texts):
                    if needle in pt.lower():
                        ev_pages[key] = i + 1
                        break

    # O texto do edital manda; o nome do arquivo é só reserva (vem com hífen/ponto).
    m = re.search(r"(\d{1,7}\s*(?:[/.\-])\s*\d{4})", hay)
    if m:
        near = hay[max(0, m.start() - 60):m.start()].lower()
        put("num_pregao", m.group(1), m.start(1), m.end(1), 0.65 if "preg" in near else 0.5)
    elif filename_hint:
        m = re.search(r"(\d{1,7}\s*(?:[/.\-])\s*\d{4})", filename_hint)
        if m:
            put("num_pregao", m.group(1), m.start(1), m.end(1), 0.5, filename_hint)

    # Data/hora da sessão: prefere a ocorrência próxima de 'sessão'/'abertura'.
    best = None
    for dm in re.finditer(r"(\d{1,2}/\d{1,2}/\d{4})", hay):
        window = hay[max(0, dm.start() - 250): dm.end() + 250].lower()
        score = sum(1 for w in ("sessão", "abertura", "disputa", "propostas") if w in window)
        if best is None or score > best[0]:
            best = (score, dm)
    if best:
        dm = best[1]
        put("data", dm.group(1), dm.start(1), dm.end(1), 0.62 if best[0] else 0.45)
        window_text = hay[max(0, dm.start() - 250): dm.end() + 250]
        tm = re.search(r"(\d{1,2}[:h]\d{2}|\d{1,2}h\b)", window_text)
        if tm:
            put("horario", tm.group(1), dm.start() - 250 + tm.start(1), dm.start() - 250 + tm.end(1), 0.6)

    # Padrão fixo da coluna: somente o código numérico da UASG (ex.: 180313).
    m = re.search(r"UASG\s*(?:nº|no\.?|número|n)?\s*[:\-]?\s*(\d{4,10})", hay, re.I)
    if m:
        put("cod_processo", m.group(1), m.start(1), m.end(1), 0.6)

    m = re.search(r"(?:órgão|orgao)\s*[:\-]\s*([^\n;]{5,90})", hay, re.I)
    if m:
        put("orgao", m.group(1).strip(), m.start(1), m.end(1), 0.5)

    for key, pattern in (
        ("valor_mensal", r"valor\s+(?:estimado\s+)?mensal[^0-9]{0,30}(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})"),
        ("valor_global", r"valor\s+(?:estimado\s+)?(?:global|total)[^0-9]{0,30}(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})"),
    ):
        m = re.search(pattern, hay, re.I)
        if m:
            put(key, m.group(1), m.start(1), m.end(1), 0.6)

    m = re.search(r"(?:vigência|prazo de vigência)[^\d]{0,40}(\d{1,3})\s*meses", hay, re.I) or \
        re.search(r"por\s+(?:um\s+período\s+de\s+)?(\d{1,3})\s*meses", hay, re.I)
    if m:
        put("meses", int(m.group(1)), m.start(1), m.end(1), 0.55)

    _SERVICO_PATTERNS = (
        ("Ar Condicionado", r"ar[\s\-]*condicionado"),
        ("Cadeado/Fechadura", r"cadeados?|fechaduras?"),
        ("Playground", r"playground|parquinho"),
        ("Academia", r"\bacademia\b"),
        ("Portaria", r"(?:servi[cç]os?|presta[cç][aã]o)[^\n]{0,60}\bportaria\b"),
        ("Vigilância", r"vigil[aâ]ncia"),
        ("Recepção", r"recep[cç][aã]o"),
    )
    for label, pattern in _SERVICO_PATTERNS:
        sm = re.search(pattern, low)
        if sm:
            put("servicos", label, sm.start(), sm.end(), 0.55)
            break

    pm = re.search(r"(\d{1,5})\s*postos?\b", hay, re.I)
    um = re.search(r"(\d{1,5})\s*unidades?\b", hay, re.I)
    if pm or um:
        starts = [x.start() for x in (pm, um) if x]
        ends = [x.end() for x in (pm, um) if x]
        qm = re.search(r"unidades?\s*\(([^)]{1,80})\)", hay, re.I) if um else None
        end = qm.end() if qm and qm.start() >= um.start() else max(ends)
        put("observacoes", hay[min(starts):end].strip(), min(starts), end, 0.55)

    m = re.search(r"modo de disputa\s*(?:é|:)?\s*(aberto(?:\s+e\s+fechado)?|fechado(?:\s+e\s+aberto)?)", hay, re.I)
    if m:
        put("tipo_disputa", m.group(1), m.start(1), m.end(1), 0.6)

    for kw, canonical in (("compras.gov.br", "Compras.gov.br"), ("licitanet", "Licitanet"),
                          ("bll", "BLL"), ("portal de compras públicas", "Portal de Compras Públicas"),
                          ("portal de compras publicas", "Portal de Compras Públicas")):
        idx = low.find(kw)
        if idx >= 0:
            put("site", canonical, idx, idx + len(kw), 0.6)
            break

    if "orçamento sigiloso" in low or "valor sigiloso" in low or "planilha sigilosa" in low:
        flags["orcamento_sigiloso"] = True
    if "vistoria" in low and ("obrigat" in low or "deverá comparecer" in low):
        flags["vistoria_obrigatoria"] = True
    if "garantia" in low and ("exig" in low or "prestação" in low):
        flags["garantia_exigida"] = True
    if "exclusiv" in low and ("me/epp" in low or "microempresa" in low):
        flags["exclusividade_me_epp"] = True
    return data, conf, ev, flags


def _quantitativo_from_text(text: str) -> str:
    """Busca CONSERVADORA de postos/unidades no texto completo do edital
    (objeto/termo de referência), para preencher Observações quando a IA não
    os trouxe no campo. Exige contexto de objeto/limpeza — listas de materiais
    e cabeçalhos de tabela ('Unidade nº 1') não contam."""
    if not text:
        return ""
    t = re.sub(r"\s+", " ", text)
    low = t.lower()
    postos = None
    for pattern in (r"\(\s*(\d{1,5})\s*postos?\s*\)",
                    r"(\d{1,5})\s*postos?\s+de\s+(?:limpeza|trabalho|portaria|vigil[aâ]ncia|recep[cç][aã]o)",
                    r"(?:totalizam|totaliza|quantitativo\s+de)\s+(\d{1,5})\s*postos?\b"):
        m = re.search(pattern, t, re.I)
        if m:
            postos = int(m.group(1))
            break
    unidades = None
    qual = ""
    m = re.search(r"(\d{1,4})\s*unidades\s*\(([^)]{1,48})\)", t, re.I)
    if m and "denomina" not in m.group(2).lower() and "órgão" not in m.group(2).lower() and "orgao" not in m.group(2).lower():
        unidades, qual = int(m.group(1)), m.group(2).strip().lower()
    else:
        m2 = re.search(r"(\d{1,4})\s*unidades\s+(escolares|prediais|administrativas|atendidas|operacionais)\b", t, re.I)
        if m2:
            unidades, qual = int(m2.group(1)), m2.group(2).strip().lower()
        else:
            for mm in re.finditer(r"(\d{1,4})\s*unidades\b", t, re.I):
                window = low[max(0, mm.start() - 140): mm.end() + 140]
                if any(k in window for k in ("limpeza", "atendimento", "prestação", "prestacao", "abrangendo")) and \
                        not any(k in window for k in ("pacote", "saco plástico", "saco plastico", "material")):
                    unidades = int(mm.group(1))
                    break
    parts = []
    if postos is not None:
        parts.append(f"{postos} posto" if postos == 1 else f"{postos} postos")
    if unidades is not None:
        part = f"{unidades} unidade" if unidades == 1 else f"{unidades} unidades"
        if qual:
            part += f" ({qual})"
        parts.append(part)
    return ", ".join(parts)


def extract_fields(*, text_result: TextResult, file_path: Path, settings,
                   filename_hint: str = "") -> dict:
    """Orquestra Gemini (texto ou visão) com fallback regex sinalizado."""

    def finish(data, conf, ev, flags, source, extra_alerts):
        flags = dict(flags or {})
        if text_result.pages_total:
            flags["paginas_total"] = int(text_result.pages_total)
        if not _postos_unidades(data.get("observacoes")) and text_result.text:
            quant = _quantitativo_from_text(text_result.text)
            if quant:
                data = dict(data)
                data["observacoes"] = quant
        return {"data": data, "confidence": conf, "evidence": ev, "flags": flags,
                "source": source, "extra_alerts": extra_alerts}

    if settings.gemini_configured:
        try:
            if text_result.needs_vision:
                data, conf, ev, flags = extract_with_gemini_vision(file_path, settings)
                source = "gemini-visao"
            else:
                data, conf, ev, flags = extract_with_gemini(text_result.text, settings)
                source = "gemini"
            return finish(data, conf, ev, flags, source, [])
        except Exception as exc:  # falha da API não perde o edital: cai para regex+revisão
            data, conf, ev, flags = extract_regex(text_result.text, filename_hint, text_result.page_texts)
            return finish(data, conf, ev, flags, "regex-fallback",
                          [f"Falha no Gemini ({exc.__class__.__name__}): {exc}. Extração por regex — revisar tudo."])
    data, conf, ev, flags = extract_regex(text_result.text, filename_hint, text_result.page_texts)
    return finish(data, conf, ev, flags, "regex-fallback",
                  ["GEMINI_API_KEY não configurada: extração por regex — revisar tudo."])
