import unittest

from app.fields import canonical_for_header
from app.validators import (
    duplicate_key,
    evaluate_auto_launch,
    normalize_cod_processo,
    normalize_date,
    normalize_num_pregao,
    normalize_servicos,
    normalize_time,
    parse_brl,
    validate_and_normalize,
)


def full_data(**over):
    base = {
        "data": "06/01/2027", "horario": "09:30", "num_pregao": "90017/2026",
        "site": "Compras.gov.br", "servicos": "Portaria",
        "orgao": "Comando de Policiamento do Interior 2", "cod_processo": "UASG 160123",
        "cidade_estado": "São Paulo/SP", "observacoes": "",
        "valor_mensal": 10000.0, "meses": 12, "valor_global": 120000.0,
        "tipo_disputa": "Aberto",
    }
    base.update(over)
    return base


def high_conf():
    return {k: 0.95 for k in full_data()}


class TestParsers(unittest.TestCase):
    def test_brl(self):
        self.assertEqual(parse_brl("R$ 1.234.567,89"), 1234567.89)
        self.assertEqual(parse_brl("10000,00"), 10000.0)
        self.assertEqual(parse_brl(5000), 5000.0)
        self.assertIsNone(parse_brl(""))

    def test_date_time(self):
        self.assertEqual(normalize_date("2027-01-06"), "06/01/2027")
        self.assertEqual(normalize_date("6 de janeiro de 2027"), "06/01/2027")
        self.assertEqual(normalize_time("9h30"), "09:30")
        self.assertEqual(normalize_time("14:00:00"), "14:00")

    def test_pregao_normaliza_separador(self):
        self.assertEqual(normalize_num_pregao("PE 90017-2026"), "90017/2026")
        self.assertEqual(normalize_num_pregao("nº 01.2027"), "01/2027")

    def test_cod_processo_somente_uasg(self):
        # Padrão fixo: só o código numérico da UASG, sem prefixo e sem processo.
        self.assertEqual(normalize_cod_processo("180313"), "180313")
        self.assertEqual(normalize_cod_processo("UASG 180313"), "180313")
        self.assertEqual(
            normalize_cod_processo("UASG 925463 – Proc. 0004471/2026-34"), "925463")
        self.assertIsNone(normalize_cod_processo("Proc. 20482/2026"))
        self.assertIsNone(normalize_cod_processo("23000.012345/2026-11"))
        self.assertIsNone(normalize_cod_processo(""))

    def test_servicos(self):
        self.assertEqual(normalize_servicos("Ar condicionado"), "Ar Condicionado")
        self.assertEqual(normalize_servicos("Instalação de cadeados e fechaduras"), "Cadeado/Fechadura")
        self.assertEqual(normalize_servicos("Cadeado/Fechadura"), "Cadeado/Fechadura")
        self.assertEqual(normalize_servicos("Playground"), "Playground")
        self.assertEqual(normalize_servicos("Academia de ginástica"), "Academia")
        self.assertEqual(normalize_servicos("Serviço de portaria"), "Portaria")
        self.assertEqual(normalize_servicos("Vigilância patrimonial"), "Vigilância")
        self.assertEqual(normalize_servicos("Recepção"), "Recepção")
        self.assertIsNone(normalize_servicos("Limpeza predial"))
        self.assertIsNone(normalize_servicos("Serviço de jardinagem"))


class TestRules(unittest.TestCase):
    def test_global_ausente_e_calculado_com_aviso_sem_bloquear(self):
        clean, alerts, flags = validate_and_normalize(
            full_data(valor_global=None), high_conf(), {}, confidence_threshold=0.75)
        self.assertEqual(clean["valor_global"], 120000.0)
        self.assertTrue(flags["valor_global_calculado"])
        self.assertFalse(flags["force_review"], alerts)

    def test_divergencia_alerta_e_mantem_valor_do_edital(self):
        clean, alerts, flags = validate_and_normalize(
            full_data(valor_global=999999.0), high_conf(), {}, confidence_threshold=0.75)
        self.assertEqual(clean["valor_global"], 999999.0)  # NÃO sobrescreve
        self.assertTrue(flags["force_review"])
        self.assertIn("divergencia_valores", flags["force_review_reasons"])
        self.assertIn("Divergência de valores", clean["comentario"])
        self.assertIn("Divergência Mensal x Meses", clean["observacoes"])

    def test_orcamento_sigiloso_zera_valores(self):
        clean, _a, flags = validate_and_normalize(
            full_data(), high_conf(), {"orcamento_sigiloso": True}, confidence_threshold=0.75)
        self.assertIsNone(clean["valor_mensal"])
        self.assertIsNone(clean["valor_global"])
        self.assertIn("Orçamento sigiloso", clean["observacoes"])
        self.assertIn("Orçamento sigiloso", clean["comentario"])

    def test_fora_de_escopo_forca_revisao(self):
        _c, _a, flags = validate_and_normalize(
            full_data(servicos="Serviço de jardinagem"), high_conf(), {}, confidence_threshold=0.75)
        self.assertTrue(flags["objeto_fora_escopo"])
        self.assertTrue(flags["force_review"])

    def test_baixa_confianca_forca_revisao(self):
        conf = high_conf(); conf["data"] = 0.4
        _c, alerts, flags = validate_and_normalize(
            full_data(), conf, {}, confidence_threshold=0.75)
        self.assertTrue(flags["force_review"])
        self.assertTrue(any("Baixa confiança em Data" in a for a in alerts))

    def test_cod_processo_normalizado_na_validacao(self):
        clean, _a, _f = validate_and_normalize(
            full_data(cod_processo="UASG 160123"), high_conf(), {}, confidence_threshold=0.75)
        self.assertEqual(clean["cod_processo"], "160123")

    def test_valores_ausentes_sem_sigilo_forca_revisao(self):
        _c, alerts, flags = validate_and_normalize(
            full_data(valor_mensal=None, valor_global=None), high_conf(), {}, confidence_threshold=0.75)
        self.assertTrue(flags["force_review"])
        self.assertIn("valores_ausentes", flags["force_review_reasons"])

    def test_comentario_automatico_de_atencao(self):
        clean, _a, _f = validate_and_normalize(
            full_data(valor_global=999999.0), high_conf(),
            {"vistoria_obrigatoria": True, "garantia_exigida": True},
            confidence_threshold=0.75)
        self.assertIn("Solicitar/agendar vistoria", clean["comentario"])
        self.assertIn("Garantia exigida", clean["comentario"])
        self.assertIn("Divergência de valores", clean["comentario"])

    def test_comentario_vazio_sem_itens_de_atencao(self):
        clean, _a, _f = validate_and_normalize(
            full_data(), high_conf(), {}, confidence_threshold=0.75)
        self.assertEqual(clean["comentario"], "")

    def test_comentario_manual_preservado_e_operacional_passa(self):
        clean, _a, _f = validate_and_normalize(
            full_data(comentario="Visita da supervisão dia 20/01",
                      observacao_operacional="Falta 12/01 coberta por Maria"),
            high_conf(), {"vistoria_obrigatoria": True},
            confidence_threshold=0.75, preserve_comentario=True)
        self.assertEqual(clean["comentario"], "Visita da supervisão dia 20/01")
        self.assertEqual(clean["observacao_operacional"], "Falta 12/01 coberta por Maria")

    def test_observacoes_so_postos_unidades(self):
        raw = ("Contratação de empresa especializada para prestação de serviços contínuos "
               "de limpeza e conservação predial, com fornecimento de mão de obra "
               "(104 postos), para 33 unidades (escolares e sede) da Secretaria Municipal de Educação.")
        clean, _a, _f = validate_and_normalize(
            full_data(observacoes=raw), high_conf(),
            {"vistoria_obrigatoria": True, "garantia_exigida": True},
            confidence_threshold=0.75)
        self.assertEqual(clean["observacoes"], "104 postos, 33 unidades (escolares e sede)")
        # checklist de atenção permanece no Comentário do painel
        self.assertIn("Solicitar/agendar vistoria", clean["comentario"])

    def test_preserva_observacoes_manuais(self):
        clean, _a, _f = validate_and_normalize(
            full_data(observacoes="Texto digitado pelo operador"),
            high_conf(), {}, confidence_threshold=0.75, preserve_observacoes=True)
        self.assertEqual(clean["observacoes"], "Texto digitado pelo operador")


class TestEvaluateAutoLaunch(unittest.TestCase):
    def test_todos_os_criterios_ok(self):
        from datetime import date
        ok, reasons, checks, geral = evaluate_auto_launch(
            full_data(), high_conf(), {}, min_conf_pct=95, today=date(2026, 12, 16))
        self.assertTrue(ok, reasons)
        self.assertEqual(geral, 95)

    def test_confianca_geral_abaixo_do_limite(self):
        from datetime import date
        conf = {k: 0.92 for k in full_data()}
        ok, reasons, checks, geral = evaluate_auto_launch(
            full_data(), conf, {}, min_conf_pct=95, today=date(2026, 12, 16))
        self.assertFalse(ok)
        self.assertEqual(geral, 92)
        self.assertTrue(any("Confiança geral 92% (mínimo 95%)" in r for r in reasons))

    def test_valor_global_errado_e_data_passada(self):
        from datetime import date
        ok, reasons, checks, _g = evaluate_auto_launch(
            full_data(valor_global=999999.0, data="01/01/2026"), high_conf(), {},
            min_conf_pct=95, today=date(2026, 12, 16))
        self.assertFalse(ok)
        self.assertIn("Valor Mensal × Meses ≠ Valor Global", reasons)
        self.assertIn("Data do pregão já passou", reasons)

    def test_duplicidade_e_obrigatorio(self):
        from datetime import date
        ok, reasons, checks, _g = evaluate_auto_launch(
            full_data(orgao=""), high_conf(), {}, min_conf_pct=95,
            today=date(2026, 12, 16), sheet_dup_row=5)
        self.assertFalse(ok)
        self.assertIn("Pregão já existe na linha 5", reasons)
        self.assertTrue(any("Campos obrigatórios ausentes" in r for r in reasons))


class TestHeadersAndKeys(unittest.TestCase):
    def test_cabecalhos_do_plano(self):
        self.assertEqual(canonical_for_header("Nº do Pregão"), "num_pregao")
        self.assertEqual(canonical_for_header("Valor Mensal (R$)"), "valor_mensal")
        self.assertEqual(canonical_for_header("Cód. e Processo"), "cod_processo")
        self.assertEqual(canonical_for_header("Tipo de Disputa"), "tipo_disputa")
        self.assertIsNone(canonical_for_header("Coluna Inventada"))
        # Comentário é só do painel: de propósito sem mapeamento para a planilha.
        self.assertIsNone(canonical_for_header("Comentário"))

    def test_chave_duplicado_ignora_pontuacao_e_acentos(self):
        a = duplicate_key("Tribunal de Contas do Estado de São Paulo", "125/2026")
        b = duplicate_key("TRIBUNAL DE CONTAS DO ESTADO DE SAO PAULO", "125-2026")
        self.assertEqual(a, b)
        # zeros à esquerda no número do pregão não mudam a chave
        self.assertEqual(duplicate_key("Procuradoria X", "01/2027"),
                         duplicate_key("PROCURADORIA X", "001/2027"))


if __name__ == "__main__":
    unittest.main()
