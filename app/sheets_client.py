"""Google Sheets via gspread + conta de serviço.

A aba é organizada em seções por mês ("JANEIRO 2027", "FEVEREIRO 2027", ...).
O lançamento INSERE a linha na seção do mês da sessão (coluna Data), ordenada
por data dentro da seção — um embaixo do outro, sem cair no fim da aba
(seção de dezembro). Se a seção do mês não existir, ela é criada na ordem.
"""
import logging
import re

from app.fields import IGNORED_HEADERS, canonical_for_header, normalize_header

log = logging.getLogger("editais.sheets")


class SheetsNotConfigured(Exception):
    pass


def _worksheet(settings):
    if not settings.google_sheet_id:
        raise SheetsNotConfigured(
            "Planilha não configurada: defina SPREADSHEET_ID (cópia de teste) ou GOOGLE_SHEET_ID no .env.")
    if not settings.sheets_credentials_exist:
        raise SheetsNotConfigured(
            "credentials.json (conta de serviço) não encontrado. Veja o passo a passo no README.md "
            "e compartilhe a planilha com o e-mail da conta de serviço.")
    import gspread

    gc = gspread.service_account(filename=str(settings.google_service_account_json))
    spreadsheet = gc.open_by_key(settings.google_sheet_id)
    if settings.google_sheet_tab_title:
        return spreadsheet.worksheet(settings.google_sheet_tab_title)
    if settings.google_sheet_gid is not None:
        try:
            return spreadsheet.get_worksheet_by_id(settings.google_sheet_gid)
        except Exception:
            pass
    return spreadsheet.sheet1


def _read_headers(ws, settings) -> list[str]:
    # A aba real tem título (linha 1) e painel de contadores (linhas 2-4):
    # os cabeçalhos estão na linha GOOGLE_SHEET_HEADER_ROW (5 nesta planilha).
    headers = [str(h).strip() for h in ws.row_values(settings.google_sheet_header_row)]
    while headers and not headers[-1]:
        headers.pop()
    if not headers:
        raise SheetsNotConfigured(
            f"A aba não tem cabeçalho na linha {settings.google_sheet_header_row} "
            "(GOOGLE_SHEET_HEADER_ROW).")
    return headers


def get_headers(settings) -> list[str]:
    return _read_headers(_worksheet(settings), settings)


def export_values(settings):
    """Todos os valores da aba (para o CSV de backup em 02-planilha)."""
    ws = _worksheet(settings)
    return ws.get_all_values(), _read_headers(ws, settings), ws.title


def _pregao_key(value):
    m = re.search(r"(\d+)\D+(\d{4})", str(value or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _uasg_of_cod(cell) -> str:
    s = str(cell or "").strip()
    m = re.search(r"UASG\D{0,15}([0-9][0-9.\-]*)", s, re.I)
    if m:
        digits = re.sub(r"\D", "", m.group(1))
        return digits if 4 <= len(digits) <= 10 else ""
    return s if re.fullmatch(r"\d{4,10}", s) else ""


def _org_tokens(text) -> set:
    import unicodedata

    h = unicodedata.normalize("NFKD", str(text or ""))
    h = "".join(c for c in h if not unicodedata.combining(c)).lower()
    stop = {"de", "do", "da", "dos", "das", "e", "o", "a", "em", "no", "na", "para", "com",
            # termos genéricos de tipo de órgão/pasta: não distinguem um órgão de outro
            "prefeitura", "municipio", "procuradoria", "secretaria", "municipal", "regional",
            "regiao", "tribunal", "instituto", "universidade", "governo", "departamento",
            "sec", "educacao", "saude", "cultura"}
    return {t for t in re.sub(r"[^a-z0-9]+", " ", h).split() if len(t) > 2 and t not in stop}


def find_duplicate_in_values(values, header_row: int, preg_idx, org_idx, cod_idx,
                             orgao, num_pregao, cod_processo, cidade_idx=None, cidade_estado=None):
    """Linha da planilha (1-based) com o mesmo pregão+órgão/UASG, ou None.
    Enxerga também linhas lançadas manualmente antes do sistema."""
    cand_key = _pregao_key(num_pregao)
    if cand_key is None or preg_idx is None:
        return None
    cand_uasg = re.sub(r"\D", "", str(cod_processo or ""))
    cand_tokens = _org_tokens(orgao)
    for idx, row in enumerate(values):
        sheet_row = idx + 1
        if sheet_row <= header_row:
            continue
        cell_preg = row[preg_idx] if preg_idx < len(row) else ""
        if _pregao_key(cell_preg) != cand_key:
            continue
        row_uasg = _uasg_of_cod(row[cod_idx]) if cod_idx is not None and cod_idx < len(row) else ""
        if cand_uasg and row_uasg:
            if cand_uasg == row_uasg:
                return sheet_row
            continue
        row_tokens = _org_tokens(row[org_idx]) if org_idx is not None and org_idx < len(row) else set()
        if cand_tokens and row_tokens:
            overlap = len(cand_tokens & row_tokens) / min(len(cand_tokens), len(row_tokens))
            if overlap >= 0.6:
                return sheet_row
            if overlap >= 0.5 and cidade_estado and cidade_idx is not None and cidade_idx < len(row):
                cand_city = _org_tokens(cidade_estado)
                row_city = _org_tokens(row[cidade_idx])
                if cand_city & row_city:
                    return sheet_row
    return None


def _norm_text(s) -> str:
    import unicodedata

    h = unicodedata.normalize("NFKD", str(s or ""))
    h = "".join(c for c in h if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", h)).strip()


def find_item_row(values, header_row: int, inverse: dict, data: dict):
    """Localiza a linha de um item pelo CONTEÚDO (não pela posição guardada,
    que desatualiza quando o usuário move linhas na planilha).
    Retorna (linha_1based, score) da melhor correspondência única ou None."""
    def cell(row, key):
        i = inverse.get(key)
        return row[i] if i is not None and i < len(row) else ""

    def cents(cell_value, db_value):
        if db_value is None:
            return False
        digits = re.sub(r"\D", "", str(cell_value or "")).lstrip("0") or None
        return digits is not None and digits == str(round(float(db_value) * 100))

    best_row, best_score, second = None, -1, -1
    for idx, row in enumerate(values):
        sheet_row = idx + 1
        if sheet_row <= header_row:
            continue
        score = 0
        if data.get("num_pregao") and _pregao_key(cell(row, "num_pregao")) == _pregao_key(data.get("num_pregao")):
            score += 3
        if data.get("data") and str(cell(row, "data")).strip() == str(data.get("data")).strip():
            score += 2
        if data.get("cod_processo") and str(cell(row, "cod_processo")).strip() == str(data.get("cod_processo")).strip():
            score += 2
        if cents(cell(row, "valor_global"), data.get("valor_global")):
            score += 2
        if data.get("orgao") and _norm_text(cell(row, "orgao")) == _norm_text(data.get("orgao")):
            score += 1
        if score > best_score:
            best_row, second, best_score = sheet_row, best_score, score
        elif score > second:
            second = score
    if best_row is not None and best_score >= 4 and best_score > second:
        return best_row, best_score
    return None


def find_sheet_duplicate(settings, orgao, num_pregao, cod_processo, cidade_estado=None):
    ws = _worksheet(settings)
    headers = _read_headers(ws, settings)
    mapping, _unknown = header_mapping(headers)
    inverse = {canonical: i for i, canonical in mapping.items()}
    values = ws.get_all_values()
    return find_duplicate_in_values(
        values, settings.google_sheet_header_row,
        inverse.get("num_pregao"), inverse.get("orgao"), inverse.get("cod_processo"),
        orgao, num_pregao, cod_processo,
        cidade_idx=inverse.get("cidade_estado"), cidade_estado=cidade_estado)


def find_sheet_duplicate_by_cod(settings, num_pregao, cod_processo):
    """Linha com o MESMO Nº do Pregão E o MESMO código (UASG) — critério do
    lançamento automático (Parte 1.7). Retorna a linha (1-based) ou None."""
    cand_key = _pregao_key(num_pregao)
    cand_cod = re.sub(r"\D", "", str(cod_processo or ""))
    if cand_key is None or not cand_cod:
        return None
    ws = _worksheet(settings)
    headers = _read_headers(ws, settings)
    mapping, _unknown = header_mapping(headers)
    inverse = {c: i for i, c in mapping.items()}
    preg_idx, cod_idx = inverse.get("num_pregao"), inverse.get("cod_processo")
    if preg_idx is None or cod_idx is None:
        return None
    for idx, row in enumerate(ws.get_all_values()):
        sheet_row = idx + 1
        if sheet_row <= settings.google_sheet_header_row:
            continue
        if preg_idx < len(row) and _pregao_key(row[preg_idx]) == cand_key \
                and _uasg_of_cod(row[cod_idx] if cod_idx < len(row) else "") == cand_cod:
            return sheet_row
    return None


def header_mapping(headers: list[str]):
    """{índice 0-based: chave canônica} e lista de cabeçalhos sem mapeamento."""
    mapping, unknown = {}, []
    for i, h in enumerate(headers):
        canonical = canonical_for_header(h)
        if canonical:
            mapping[i] = canonical
        elif h and normalize_header(h) not in IGNORED_HEADERS:
            unknown.append(h)
    return mapping, unknown


MONTH_NAMES = ["JANEIRO", "FEVEREIRO", "MARÇO", "ABRIL", "MAIO", "JUNHO",
               "JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO", "NOVEMBRO", "DEZEMBRO"]


def _date_key(value):
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(value or ""))
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return (y, mo, d) if 1 <= mo <= 12 and 1 <= d <= 31 else None


def _separator_key(cell):
    m = re.match(r"\s*([A-ZÇ]+)\s+(\d{4})\s*$", str(cell or "").upper())
    if not m or m.group(1) not in MONTH_NAMES:
        return None
    return (int(m.group(2)), MONTH_NAMES.index(m.group(1)) + 1)


def _find_insert_position(values, header_row: int, preg_idx, data_idx, target_date):
    """(linha 1-based de inserção, precisa criar a seção do mês?, rótulo).
    A linha entra na seção do mês da Data da sessão, ordenada por data dentro
    da seção — consecutiva às demais, nunca no fim da aba/seção de dezembro."""
    separators = []
    data_rows = []
    for idx, row in enumerate(values):
        sheet_row = idx + 1
        if sheet_row <= header_row:
            continue
        sep_key = _separator_key(row[0] if row else "")
        if sep_key:
            separators.append((sep_key, sheet_row))
            continue
        if preg_idx is not None and preg_idx < len(row) and str(row[preg_idx]).strip():
            data_rows.append(sheet_row)
    last_data = max(data_rows) if data_rows else header_row
    target = _date_key(target_date)
    if target is None:
        return last_data + 1, False, None
    ymd = (target[0], target[1])
    sep_map = {k: r for k, r in separators}
    if ymd in sep_map:
        start = sep_map[ymd] + 1
        later = [r for k, r in separators if k > ymd]
        end = (min(later) - 1) if later else len(values)
        section_rows = [r for r in data_rows if start <= r <= end]
        if not section_rows:
            return start, False, None
        last_le = None
        for r in section_rows:
            row = values[r - 1]
            dk = _date_key(row[data_idx] if data_idx is not None and data_idx < len(row) else "")
            if dk and dk <= target:
                last_le = r
        return (last_le + 1 if last_le is not None else section_rows[0]), False, None
    label = f"{MONTH_NAMES[ymd[1] - 1]} {ymd[0]}"
    greater = [r for k, r in separators if k > ymd]
    if greater:
        return min(greater), True, label
    return last_data + 1, True, label


def _format_template_row(values, header_row: int, preg_idx, pos: int, needs_separator: bool):
    """Linha-modelo (já com os deslocamentos pós-inserção) cujo formato deve ser
    copiado para a linha inserida. PADRÃO OFICIAL: a primeira linha de dados da
    aba (hoje a linha 7) — toda inserção nasce com a configuração dela
    (fonte, bordas, formatos de data/número, sem link sublinhado no site)."""
    first_data = None
    if preg_idx is not None:
        for idx, row in enumerate(values):
            sheet_row = idx + 1
            if sheet_row <= header_row:
                continue
            if _separator_key(row[0] if row else ""):
                continue
            if preg_idx < len(row) and str(row[preg_idx]).strip():
                first_data = sheet_row
                break
    if first_data is not None:
        shift = 0
        if pos <= first_data:
            shift += 1  # inserção dos dados desloca a linha-modelo
            if needs_separator:
                shift += 1  # inserção do separador desloca também
        return first_data + shift
    if needs_separator:
        return pos - 1 if pos - 1 > header_row else None
    if pos >= 2 and _separator_key(values[pos - 2][0] if values[pos - 2] else ""):
        return pos + 1
    return pos - 1 if pos - 1 > header_row else None


def _copy_row_format(ws, template_row: int, dest_row: int, ncols: int) -> None:
    body = {"requests": [{
        "copyPaste": {
            "source": {"sheetId": ws.id, "startRowIndex": template_row - 1, "endRowIndex": template_row,
                       "startColumnIndex": 0, "endColumnIndex": ncols},
            "destination": {"sheetId": ws.id, "startRowIndex": dest_row - 1, "endRowIndex": dest_row,
                            "startColumnIndex": 0, "endColumnIndex": ncols},
            "pasteType": "PASTE_FORMAT",
            "pasteOrientation": "NORMAL",
        }}]}
    ws.spreadsheet.batch_update(body)


def _clear_hyperlinks(ws, row_number: int, ncols: int, site_idx=None) -> None:
    """Remove links criados pelo USER_ENTERED (ex.: 'Compras.gov.br' sublinhado),
    mantendo o padrão das linhas manuais (texto puro)."""
    cells = [{} for _ in range(ncols)]
    if site_idx is not None and site_idx < ncols:
        cells[site_idx] = {"userEnteredFormat": {"hyperlinkDisplayType": "PLAIN_TEXT", "textFormat": {"underline": False}}}
    body = {"requests": [{
        "updateCells": {
            "range": {"sheetId": ws.id, "startRowIndex": row_number - 1, "endRowIndex": row_number,
                      "startColumnIndex": 0, "endColumnIndex": ncols},
            "rows": [{"values": cells}],
            "fields": "hyperlink,userEnteredFormat.textFormat.link,userEnteredFormat.textFormat.underline,userEnteredFormat.hyperlinkDisplayType",
        }}]}
    ws.spreadsheet.batch_update(body)


def append_row(settings, clean_data: dict) -> tuple[int | None, list[str], list[str]]:
    """Insere UMA linha na seção do mês da sessão (ordenada por Data).
    Retorna (nº da linha inserida, cabeçalhos usados, cabeçalhos sem mapeamento)."""
    ws = _worksheet(settings)
    headers = _read_headers(ws, settings)
    mapping, unknown = header_mapping(headers)
    row = []
    for i in range(len(headers)):
        canonical = mapping.get(i)
        value = clean_data.get(canonical) if canonical else None
        row.append("" if value is None else value)
    if not any(v != "" for v in row):
        raise SheetsNotConfigured("Linha vazia: nenhum campo mapeado para os cabeçalhos da planilha.")
    inverse = {canonical: i for i, canonical in mapping.items()}
    values = ws.get_all_values()
    pos, needs_separator, label = _find_insert_position(
        values, settings.google_sheet_header_row,
        inverse.get("num_pregao"), inverse.get("data"), clean_data.get("data"))
    template_row = _format_template_row(
        values, settings.google_sheet_header_row, inverse.get("num_pregao"), pos, needs_separator)
    inserted = 0
    if needs_separator and label:
        ws.insert_row([label], index=pos, value_input_option="USER_ENTERED", inherit_from_before=False)
        pos += 1
        inserted += 1
    ws.insert_row(row, index=pos, value_input_option="USER_ENTERED", inherit_from_before=True)
    inserted += 1
    if template_row:
        try:
            _copy_row_format(ws, template_row, pos, len(headers))
        except Exception as exc:  # formato é cosmético: nunca derruba o lançamento
            log.warning("Não foi possível copiar o formato da linha %s para a inserida %s: %s",
                        template_row, pos, exc)
    try:
        _clear_hyperlinks(ws, pos, len(headers), inverse.get("site"))
    except Exception as exc:  # cosmético: nunca derruba o lançamento
        log.warning("Não foi possível remover hiperlinks da linha inserida %s: %s", pos, exc)
    return pos, headers, unknown, inserted
