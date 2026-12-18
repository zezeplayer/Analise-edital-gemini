"""Normalização e regras de negócio. Divergência é ALERTA, nunca correção
silenciosa do valor do edital (recomendação aplicada)."""
import re
import unicodedata
from datetime import datetime

from app.fields import (
    ALLOWED_DISPUTA,
    ALLOWED_SERVICOS,
    FIELD_KEYS,
    KNOWN_SITES,
    LABELS,
    OBS_CHECKLIST,
    REQUIRED_FIELDS,
)

MESES_PT = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def parse_brl(value):
    """'R$ 1.234.567,89' / 1234567.89 / '1234567,89' -> float | None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("R$", "").replace("\xa0", " ").strip()
    s = re.sub(r"[^0-9\.,\-]", "", s)
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_meses(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    m = re.search(r"\d{1,3}", str(value))
    return int(m.group()) if m else None


def normalize_date(value):
    if not value:
        return None
    s = str(value).strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d/%m/%Y")
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})", s)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).strftime("%d/%m/%Y")
        except ValueError:
            return None
    low = _strip_accents(s.lower())
    m = re.search(r"(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", low)
    if m and m.group(2) in MESES_PT:
        try:
            return datetime(int(m.group(3)), MESES_PT[m.group(2)], int(m.group(1))).strftime("%d/%m/%Y")
        except ValueError:
            return None
    return None


def normalize_time(value):
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(\d{1,2})\s*[:h]\s*(\d{2})", s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"^(\d{1,2})\s*h\b", s.lower())
        if not m:
            return None
        h, mi = int(m.group(1)), 0
    if 0 <= h <= 23 and 0 <= mi <= 59:
        return f"{h:02d}:{mi:02d}"
    return None


def normalize_num_pregao(value):
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(\d{1,7})\s*(?:[/.\-])\s*(\d{4})", s)
    if m:
        return f"{m.group(1)}/{m.group(2)}"  # forma canônica do plano: 90012/2026
    m = re.search(r"(\d{1,7})/(\d{2})\b", s)
    if m:
        return f"{m.group(1)}/20{m.group(2)}"
    return None


def normalize_cod_processo(value):
    """Padronização solicitada: a coluna guarda SOMENTE o código numérico da
    UASG (ex.: '180313') — sem o prefixo 'UASG' e sem o nº do processo.
    Valor sem UASG reconhecível (ex.: só o número do processo) -> None."""
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"UASG\D{0,15}([0-9][0-9.\-]*)", s, re.I)
    if m:
        digits = re.sub(r"\D", "", m.group(1))
        return digits if 4 <= len(digits) <= 10 else None
    if "/" in s:
        return None  # formato de processo (ex.: 20482/2026), não é UASG
    digits = re.sub(r"\D", "", s)
    if re.fullmatch(r"[0-9][0-9.\-]*", s) and 4 <= len(digits) <= 10:
        return digits
    return None


_SERVICOS_KEYWORDS = [
    ("Ar Condicionado", ("ar condicionado", "ar-condicionado", "climatizacao")),
    ("Cadeado/Fechadura", ("cadeado", "fechadura", "fechaduras", "cadeados")),
    ("Playground", ("playground", "parquinho")),
    ("Academia", ("academia",)),
    ("Portaria", ("portaria",)),
    ("Vigilância", ("vigilancia",)),
    ("Recepção", ("recepcao",)),
]


def normalize_servicos(value):
    if not value:
        return None
    raw = str(value).strip()
    low = _strip_accents(raw.lower())
    norm = re.sub(r"[^a-z0-9]+", " ", low).strip()
    # Rótulo canônico exato (ex.: 'Cadeado/Fechadura') tem prioridade.
    for canonical in ALLOWED_SERVICOS:
        if norm == _strip_accents(canonical.lower()):
            return canonical
    for canonical, keywords in _SERVICOS_KEYWORDS:
        for kw in keywords:
            if re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", low):
                return canonical
    return None


def normalize_disputa(value):
    if not value:
        return None
    low = _strip_accents(str(value).lower())
    if "aberto" in low and "fechado" in low:
        return "Aberto e fechado" if low.find("aberto") < low.find("fechado") else "Fechado e aberto"
    if "aberto" in low:
        return "Aberto"
    if "fechado" in low:
        return "Fechado"
    return None


_SITE_MAP = [
    ("compras.gov.br", "Compras.gov.br"), ("comprasnet", "Compras.gov.br"),
    ("bll", "BLL"), ("licitanet", "Licitanet"),
    ("portal de compras", "Portal de Compras Públicas"), ("portalcompraspublicas", "Portal de Compras Públicas"),
    ("bnc", "BNC"), ("bolsa nacional", "BNC"),
    ("licitacoes-e", "Licitações-e"), ("licitações-e", "Licitações-e"), ("licitacao-e", "Licitações-e"),
]


def normalize_site(value):
    if not value:
        return None
    raw = str(value).strip()
    low = _strip_accents(raw.lower())
    for key, canonical in _SITE_MAP:
        if _strip_accents(key.lower()) in low:
            return canonical
    return raw


def _postos_unidades(text) -> str:
    """Padrão FIXO do campo Observações (pedido do usuário): apenas o quantitativo
    operacional — ex.: '104 postos, 33 unidades (escolares e sede)'.
    Sem postos/unidades explícitos no texto, retorna ''."""
    t = re.sub(r"\s+", " ", str(text or ""))
    parts = []
    m = re.search(r"(\d{1,5})\s*postos?\b", t, re.I)
    if m:
        parts.append(f"{int(m.group(1))} postos")
    m = re.search(r"(\d{1,5})\s*unidades?\b", t, re.I)
    if m:
        part = f"{int(m.group(1))} unidades"
        q = re.search(r"unidades?\s*\(([^)]{1,80})\)", t, re.I)
        if q:
            part += f" ({q.group(1).strip().lower()})"
        parts.append(part)
    return ", ".join(parts)


def duplicate_key(orgao, num_pregao) -> str:
    s = str(num_pregao or "")
    m = re.search(r"(\d+)\D+(\d{4})", s)
    if m:
        preg = f"{int(m.group(1))}|{int(m.group(2))}"  # 01/2027 == 001/2027
    else:
        preg = re.sub(r"\D", "", s).lstrip("0")
    org = re.sub(r"[^a-z0-9]+", " ", _strip_accents(str(orgao or "").lower())).strip()
    org = re.sub(r"\s+", " ", org)
    return f"{preg}|{org}" if preg and org else ""


def validate_and_normalize(data: dict, confidence: dict | None = None,
                           flags: dict | None = None,
                           confidence_threshold: float = 0.75,
                           preserve_observacoes: bool = False,
                           preserve_comentario: bool = False,
                           extra_alerts=None):
    """Retorna (clean, alerts, flags_out). flags_out['force_review'] lista os
    motivos bloqueantes; observações informativas (ex.: global calculado)
    não bloqueiam o lançamento automático."""
    confidence = confidence or {}
    flags_in = dict(flags or {})
    alerts = list(extra_alerts or [])
    reasons = []
    clean = {}

    raw_obs = str(data.get("observacoes") or "")
    raw_comentario = str(data.get("comentario") or "")
    low_conf_labels: list[str] = []
    sigiloso = bool(flags_in.get("orcamento_sigiloso")) or "sigilos" in _strip_accents(raw_obs.lower())

    clean["data"] = normalize_date(data.get("data"))
    clean["horario"] = normalize_time(data.get("horario"))
    clean["num_pregao"] = normalize_num_pregao(data.get("num_pregao"))
    clean["site"] = normalize_site(data.get("site"))
    serv_raw = data.get("servicos")
    clean["servicos"] = normalize_servicos(serv_raw)
    clean["orgao"] = str(data.get("orgao") or "").strip() or None
    clean["cod_processo"] = normalize_cod_processo(data.get("cod_processo"))
    clean["cidade_estado"] = str(data.get("cidade_estado") or "").strip() or None
    clean["meses"] = parse_meses(data.get("meses"))
    clean["valor_mensal"] = parse_brl(data.get("valor_mensal"))
    clean["valor_global"] = parse_brl(data.get("valor_global"))
    clean["tipo_disputa"] = normalize_disputa(data.get("tipo_disputa"))

    if serv_raw and not clean["servicos"]:
        flags_in["objeto_fora_escopo"] = True

    # --- Valores: sigiloso zera; global ausente é calculado; divergência alerta sem sobrescrever.
    global_calculado = False
    divergencia = False
    if sigiloso:
        clean["valor_mensal"] = None
        clean["valor_global"] = None
        alerts.append("Orçamento sigiloso: valores em branco.")
    else:
        mensal, meses, glob = clean["valor_mensal"], clean["meses"], clean["valor_global"]
        if mensal is not None and meses and glob is None:
            clean["valor_global"] = round(mensal * meses, 2)
            global_calculado = True
            alerts.append(f"Valor Global calculado (Mensal x Meses): R$ {clean['valor_global']:,.2f}.")
        elif mensal is not None and meses and glob is not None:
            calc = round(mensal * meses, 2)
            diff = round(glob - calc, 2)
            if abs(diff) > 0.01:
                divergencia = True
                alerts.append(
                    f"Divergência de valores: edital R$ {glob:,.2f} != Mensal x Meses (R$ {calc:,.2f}); "
                    f"diferença de R$ {diff:,.2f}. Valor do edital mantido — conferir.")
                reasons.append("divergencia_valores")
        if mensal is None and glob is not None:
            alerts.append("Valor Mensal não localizado (apenas o Global consta).")

    # --- Sem nenhum valor e sem sigilo sinalizado: incompleto, não lança sozinho.
    if not sigiloso and clean["valor_mensal"] is None and clean["valor_global"] is None:
        alerts.append("Valores mensal/global não localizados — conferir (a menos que o orçamento seja sigiloso).")
        reasons.append("valores_ausentes")

    # --- Escopo
    if flags_in.get("objeto_fora_escopo"):
        alerts.append("Objeto fora do escopo (não corresponde aos serviços cadastrados): revisão manual obrigatória.")
        reasons.append("fora_de_escopo")

    # --- Obrigatórios ausentes
    missing = []
    for key in REQUIRED_FIELDS:
        if not clean.get(key):
            missing.append(LABELS[key])
    if missing:
        alerts.append("Campo(s) não localizado(s): " + ", ".join(missing) + ".")
        reasons.append("campos_obrigatorios_ausentes")

    # --- Confiança baixa
    for key, conf in (confidence or {}).items():
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if clean.get(key) not in (None, "") and c < confidence_threshold:
            alerts.append(f"Baixa confiança em {LABELS.get(key, key)} ({c:.0%}).")
            reasons.append(f"baixa_confianca:{key}")
            low_conf_labels.append(LABELS.get(key, key))

    # --- Formatos duvidosos
    if data.get("data") and not clean["data"]:
        alerts.append("Data em formato não reconhecido — conferir manualmente.")
        reasons.append("formato_data")
    if data.get("horario") and not clean["horario"]:
        alerts.append("Horário em formato não reconhecido — conferir manualmente.")
        reasons.append("formato_horario")
    if data.get("num_pregao") and not clean["num_pregao"]:
        alerts.append("Nº do Pregão em formato não reconhecido — conferir manualmente.")
        reasons.append("formato_pregao")
    if data.get("cod_processo") and not clean["cod_processo"]:
        alerts.append("Cód. e Processo: nenhum código UASG reconhecido no valor extraído "
                      "(o nº do processo não é gravado nesta coluna) — conferir.")
    if clean["site"] and clean["site"] not in KNOWN_SITES:
        alerts.append(f"Site '{clean['site']}' fora da lista conhecida — confirmar.")
    if data.get("tipo_disputa") and not clean["tipo_disputa"]:
        alerts.append("Tipo de Disputa não reconhecido — conferir manualmente.")
        reasons.append("formato_disputa")

    # --- Observações: postos/unidades quando constam no edital (padrão pedido
    # pelo usuário); sem quantitativos, volta à checklist CURTA de atenção
    # (nunca a frase completa do objeto) para a célula não ficar em branco.
    if preserve_observacoes:
        clean["observacoes"] = raw_obs.strip()[:500]
    else:
        quantitativo = _postos_unidades(raw_obs)
        if quantitativo:
            clean["observacoes"] = quantitativo
        else:
            parts = []
            if flags_in.get("vistoria_obrigatoria"):
                parts.append("Vistoria obrigatória")
            elif "facultativa" in _strip_accents(raw_obs.lower()):
                parts.append("Vistoria facultativa")
            if flags_in.get("garantia_exigida"):
                parts.append("Garantia exigida")
            if flags_in.get("exclusividade_me_epp"):
                parts.append("Exclusividade ME/EPP")
            if sigiloso:
                parts.append("Orçamento sigiloso")
            if missing:
                parts.append("Não localizado: " + ", ".join(missing))
            if divergencia:
                parts.append("Divergência Mensal x Meses — conferir")
            if global_calculado:
                parts.append("Global calculado (Mensal x Meses)")
            clean["observacoes"] = "; ".join(parts)[:500]

    # --- Comentário (somente painel, nunca vai à planilha): atenção/providências
    # do edital, composto das flags/motivos acima. Manual só via edição no painel.
    if preserve_comentario:
        clean["comentario"] = raw_comentario.strip()[:500]
    else:
        cparts = []
        if flags_in.get("vistoria_obrigatoria"):
            cparts.append("Solicitar/agendar vistoria")
        elif "facultativa" in _strip_accents(raw_obs.lower()):
            cparts.append("Vistoria facultativa — verificar condições")
        if flags_in.get("garantia_exigida"):
            cparts.append("Garantia exigida — verificar termos")
        if flags_in.get("exclusividade_me_epp"):
            cparts.append("Exclusividade ME/EPP")
        if sigiloso:
            cparts.append("Orçamento sigiloso — acompanhar divulgação após os lances")
        if divergencia:
            cparts.append("Divergência de valores — providenciar conferência")
        if "valores_ausentes" in reasons:
            cparts.append("Valores não localizados — conferir anexos/planilha de custos")
        if missing:
            cparts.append("Campos obrigatórios não localizados: " + ", ".join(missing))
        if low_conf_labels:
            cparts.append("Baixa confiança: " + ", ".join(low_conf_labels))
        if flags_in.get("objeto_fora_escopo"):
            cparts.append("Objeto fora do escopo — avaliar participação")
        clean["comentario"] = "; ".join(cparts)[:500]
    # Anotação operacional manual do painel (faltas, substituições, coberturas,
    # remanejamentos): apenas repassa, nunca vai à planilha.
    clean["observacao_operacional"] = str(data.get("observacao_operacional") or "").strip()[:1000]

    _conf_vals = []
    for _k in FIELD_KEYS:
        try:
            _conf_vals.append(float((confidence or {}).get(_k) or 0))
        except (TypeError, ValueError):
            _conf_vals.append(0.0)
    confianca_geral = round(sum(_conf_vals) / len(_conf_vals) * 100) if _conf_vals else 0

    flags_out = {
        "confianca_geral": confianca_geral,
        "orcamento_sigiloso": sigiloso,
        "objeto_fora_escopo": bool(flags_in.get("objeto_fora_escopo")),
        "vistoria_obrigatoria": bool(flags_in.get("vistoria_obrigatoria")),
        "garantia_exigida": bool(flags_in.get("garantia_exigida")),
        "exclusividade_me_epp": bool(flags_in.get("exclusividade_me_epp")),
        "valor_global_calculado": global_calculado,
        "force_review": bool(reasons),
        "force_review_reasons": reasons,
    }
    return clean, alerts, flags_out


def evaluate_auto_launch(clean: dict, confidence: dict | None = None, flags: dict | None = None,
                         min_conf_pct: float = 95.0, today=None, sheet_dup_row=None):
    """Critérios do lançamento AUTOMÁTICO (pedido novo, Parte 1.7) — TODAS devem passar:
    confiança geral >= limite; Mensal×Meses = Global (±R$0,10); data válida e futura;
    obrigatórios preenchidos (sem 'Não localizado'); sem duplicidade pregão+código
    na planilha (sheet_dup_row localizada pelo chamador). Retorna (ok, motivos, checagens, geral%)."""
    confidence = confidence or {}
    vals = []
    for k in FIELD_KEYS:
        try:
            vals.append(float(confidence.get(k) or 0))
        except (TypeError, ValueError):
            vals.append(0.0)
    overall = round(sum(vals) / len(vals) * 100) if vals else 0
    min_txt = str(int(min_conf_pct)) if float(min_conf_pct).is_integer() else str(min_conf_pct)
    checks: dict[str, bool] = {}
    reasons: list[str] = []

    checks["confianca"] = overall >= min_conf_pct
    if not checks["confianca"]:
        reasons.append(f"Confiança geral {overall}% (mínimo {min_txt}%)")

    mensal, meses, glob = clean.get("valor_mensal"), clean.get("meses"), clean.get("valor_global")
    if mensal is not None and meses and glob is not None:
        checks["valores"] = abs(mensal * meses - glob) <= 0.10 + 1e-9
        if not checks["valores"]:
            reasons.append("Valor Mensal × Meses ≠ Valor Global")
    else:
        checks["valores"] = False
        reasons.append("Valores incompletos para conferência (mensal/meses/global)")

    today = today or datetime.now().date()
    parsed = None
    if clean.get("data"):
        try:
            parsed = datetime.strptime(str(clean["data"]).strip(), "%d/%m/%Y").date()
        except ValueError:
            parsed = None
    checks["data"] = parsed is not None and parsed >= today
    if not checks["data"]:
        reasons.append("Data do pregão já passou" if parsed else "Data do pregão inválida ou não localizada")

    missing = [LABELS[k] for k in REQUIRED_FIELDS if not clean.get(k)]
    nao_loc = [LABELS[k] for k in FIELD_KEYS
               if clean.get(k) and "nao localizado" in _strip_accents(str(clean[k]).lower())]
    faltantes = missing + [x for x in nao_loc if x not in missing]
    checks["obrigatorios"] = not faltantes
    if faltantes:
        reasons.append("Campos obrigatórios ausentes: " + ", ".join(faltantes))

    checks["duplicidade"] = sheet_dup_row is None
    if sheet_dup_row is not None:
        reasons.append(f"Pregão já existe na linha {sheet_dup_row}")

    return all(checks.values()), reasons, checks, overall
