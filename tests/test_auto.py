import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app.db as db_module
from app.config import Settings, parse_auto_mode
from app.processing import DuplicateLaunchError, _retry_delay, _should_retry_extraction, auto_launch_pending
from app.sheets_client import _find_insert_position, _format_template_row, find_duplicate_in_values, find_item_row

HEADERS = ["Data", "Horário", "Nº do Pregão", "Site", "Serviços", "Órgão",
           "Cód. e Processo", "Cidade / Estado", "Observações", "Valor Mensal (R$)",
           "Meses", "Valor Global (R$)", "Tipo de Disputa", "Empresa", "Situação", "", "Legenda"]


def sheet_values():
    rows = [["Título"], [], [], []] + [HEADERS]
    rows.append(["05/01/2027", "08:00", "167/2026", "BR Conectado", "Escolar",
                 "PREFEITURA DE PINDAMONHANGABA - SEC. EDUCAÇÃO", "20482/2026"])
    rows.append(["19/01/2027", "09:00", "001/2027", "Compras.gov.br", "Predial",
                 "PROCURADORIA REGIONAL DA REPUBLICA 3ª REGIÃO", "200204"])
    return rows  # cabeçalho na linha 5; dados nas linhas 6 e 7


class TestSheetDuplicate(unittest.TestCase):
    def test_detecta_linha_manual_existente(self):
        found = find_duplicate_in_values(
            sheet_values(), 5, 2, 5, 6,
            "Prefeitura Municipal de Pindamonhangaba", "167/2026", "")
        self.assertEqual(found, 6)

    def test_detecta_variante_municipio_da_pindamonhangaba(self):
        # Regressão real (17/12): órgão extraído 'MUNICÍPIO DE PINDAMONHANGABA'
        # vs linha manual 'PREFEITURA DE PINDAMONHANGABA - SEC. EDUCAÇÃO'.
        found = find_duplicate_in_values(
            sheet_values(), 5, 2, 5, 6,
            "MUNICÍPIO DE PINDAMONHANGABA", "167/2026", "",
            cidade_idx=7, cidade_estado="Pindamonhangaba/SP")
        self.assertEqual(found, 6)

    def test_nao_confunde_orgaos_diferentes_com_mesmo_numero(self):
        found = find_duplicate_in_values(
            sheet_values(), 5, 2, 5, 6,
            "Procuradoria Regional do Trabalho da 2ª Região", "01/2027", "")
        self.assertIsNone(found)


def section_values():
    return [
        ["Título"], [], [], [], HEADERS,                       # linhas 1-5 (cabeçalho na 5)
        ["JANEIRO 2027"],                                      # 6
        ["05/01/2027", "", "167/2026"],                        # 7
        ["29/12/2026", "", "43/2026"],                         # 8
        ["14/12/2026", "", "001/2027"],                        # 9
        ["FEVEREIRO 2027"],                                    # 10
        ["20/02/2027", "", "999/2027"],                        # 11
    ]


class TestInsertPosition(unittest.TestCase):
    def pos(self, target):
        return _find_insert_position(section_values(), 5, 2, 0, target)

    def test_entra_no_fim_da_secao_do_mes_em_ordem(self):
        # Depois da última linha de janeiro com data <= 06/01 (todas as de dez/05jan)
        self.assertEqual(self.pos("06/01/2027"), (10, False, None))

    def test_antes_da_primeira_linha_se_todas_posteriores(self):
        self.assertEqual(self.pos("10/02/2027"), (11, False, None))

    def test_secao_vazia_insere_logo_apos_o_separador(self):
        values = section_values()
        values[10] = [""]  # fevereiro sem dados
        self.assertEqual(_find_insert_position(values, 5, 2, 0, "10/02/2027"), (11, False, None))

    def test_mes_sem_secao_cria_separador_na_ordem(self):
        self.assertEqual(self.pos("01/12/2026"), (6, True, "DEZEMBRO 2026"))

    def test_sem_data_insere_apos_ultima_linha_de_dados(self):
        self.assertEqual(self.pos(None), (12, False, None))

    def test_linha_modelo_de_formato(self):
        vals = section_values()
        # Padrão oficial: a primeira linha de dados da aba (linha 7 no fixture é a linha 7).
        self.assertEqual(_format_template_row(vals, 5, 2, 10, False), 7)
        # Inserção depois da primeira linha: modelo continua sendo ela.
        self.assertEqual(_format_template_row(vals, 5, 2, 11, False), 7)
        # Inserção antes/até a primeira linha: modelo desloca +1.
        self.assertEqual(_format_template_row(vals, 5, 2, 7, False), 8)
        # Criando seção antes de janeiro: modelo desloca +2 (separador + dados).
        self.assertEqual(_format_template_row(vals, 5, 2, 6, True), 9)


def valid_data(**over):
    base = {"data": "20/01/2027", "horario": "09:00", "num_pregao": "125/2026",
            "site": "Compras.gov.br", "servicos": "Portaria", "orgao": "Tribunal de Contas",
            "cod_processo": "925463", "cidade_estado": "São Paulo/SP", "observacoes": "",
            "valor_mensal": 10000.0, "meses": 12, "valor_global": 120000.0,
            "tipo_disputa": "Aberto"}
    base.update(over)
    return base


def fake_item(iid, status="needs_review", **over):
    return {"id": iid, "status": status, "data": valid_data(**over),
            "confidence": {k: 0.95 for k in valid_data()}, "flags": {}, "alerts": [],
            "extraction_source": "gemini"}


class TestExtractionRetry(unittest.TestCase):
    def test_falha_gemini_retenta_ate_o_limite(self):
        alerts = ["Falha no Gemini (ServerError): 503 UNAVAILABLE ..."]
        self.assertTrue(_should_retry_extraction(alerts, 1))
        self.assertTrue(_should_retry_extraction(alerts, 3))
        self.assertFalse(_should_retry_extraction(alerts, 4))
        self.assertFalse(_should_retry_extraction(["GEMINI_API_KEY não configurada"], 1))
        self.assertEqual((_retry_delay(1), _retry_delay(2), _retry_delay(3)), (30, 90, 180))


def _row(data="", preg="", orgao="", cod="", global_=""):
    r = [""] * 12
    r[0], r[2], r[5], r[6], r[11] = data, preg, orgao, cod, global_
    return r


class TestFindItemRow(unittest.TestCase):
    INV = {"data": 0, "num_pregao": 2, "orgao": 5, "cod_processo": 6, "valor_global": 11}

    def test_localiza_pela_linha_do_sistema_e_nao_pela_manual(self):
        values = [["t"], [], [], [], ["h"] * 12,
                  _row("05/01/2027", "167/2026", "PREFEITURA DE PINDAMONHANGABA - SEC. EDUCAÇÃO",
                       "20482/2026", "R$ 8.942.153,64"),
                  _row("05/01/2027", "167/2026", "MUNICÍPIO DE PINDAMONHANGABA", "", "R$ 8.942.153,64")]
        data = {"num_pregao": "167/2026", "data": "05/01/2027", "cod_processo": None,
                "valor_global": 8942153.64, "orgao": "MUNICÍPIO DE PINDAMONHANGABA"}
        self.assertEqual(find_item_row(values, 5, self.INV, data), (7, 8))

    def test_localiza_mesmo_com_pregao_editado_na_planilha(self):
        values = [["t"], [], [], [], ["h"] * 12,
                  _row("14/01/2027", "46143", "", "", "R$ 48.988.354,20")]
        data = {"num_pregao": "05/2026", "data": "14/01/2027", "cod_processo": None,
                "valor_global": 48988354.2, "orgao": ""}
        self.assertEqual(find_item_row(values, 5, self.INV, data), (6, 4))


class TestAutoMode(unittest.TestCase):
    def test_parse_auto_mode(self):
        self.assertEqual(parse_auto_mode("true"), "guarded")
        self.assertEqual(parse_auto_mode("always"), "guarded")
        self.assertEqual(parse_auto_mode("clean"), "guarded")
        self.assertEqual(parse_auto_mode("false"), "off")
        self.assertEqual(parse_auto_mode(""), "off")


class TestAutoLaunchPending(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        settings = Settings(base_dir=Path(self._td.name), data_dir=Path(self._td.name))
        patcher = mock.patch.object(db_module, "get_settings", return_value=settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        db_module.init_db()
    def test_varredura_guardada_lanca_so_os_validos(self):
        launched = []

        def fake_launcher(item_id, launch_type="manual"):
            if item_id == 999002:
                raise DuplicateLaunchError("já consta na planilha (linha 7)")
            launched.append((item_id, launch_type))

        items = [
            fake_item(999001),                                   # válido -> lança (automático)
            fake_item(999002, num_pregao="167/2026"),            # duplicado na planilha -> bloqueia
            fake_item(999003, valor_mensal=None, valor_global=None),  # sem valores -> revisão
            fake_item(999004, status="launched"),                # ignorado
        ]
        counts = auto_launch_pending(items=items, launcher=fake_launcher, auto_mode="guarded")
        self.assertEqual(launched, [(999001, "automatico")])
        self.assertEqual(counts["launched"], 1)
        self.assertEqual(counts["skipped_duplicate"], 1)
        self.assertEqual(counts["skipped_force"], 1)

    def test_varredura_nao_lanca_regex(self):
        launched = []

        def fake_launcher(item_id, launch_type="manual"):
            launched.append(item_id)

        regex_item = fake_item(999013)
        regex_item["extraction_source"] = "regex-fallback"
        counts = auto_launch_pending(items=[regex_item], launcher=fake_launcher, auto_mode="guarded")
        self.assertEqual(launched, [])
        self.assertEqual(counts["skipped_regex"], 1)


class TestShiftLaunchedRows(unittest.TestCase):
    def test_desloca_apenas_lancados_a_partir_da_linha(self):
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(base_dir=Path(td), data_dir=Path(td))
            with mock.patch.object(db_module, "get_settings", return_value=settings):
                db_module.init_db()
                with db_module.connect() as conn:
                    for i, (status, row) in enumerate(
                            [("launched", 22), ("launched", 25), ("needs_review", 30)], start=1):
                        conn.execute(
                            "INSERT INTO items (file_hash, filename, status, sheet_row, created_at, updated_at)"
                            " VALUES (?, ?, ?, ?, 'x', 'x')", (f"h{i}", f"f{i}.pdf", status, row))
                db_module.shift_launched_rows(24, 2)
                with db_module.connect() as conn:
                    rows = [r[0] for r in conn.execute("SELECT sheet_row FROM items ORDER BY id")]
                self.assertEqual(rows, [22, 27, 30])


if __name__ == "__main__":
    unittest.main()
