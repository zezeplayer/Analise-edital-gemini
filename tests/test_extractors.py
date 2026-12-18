import tempfile
import unittest
import zipfile
from pathlib import Path

from app.ai_extractor import _quantitativo_from_text, extract_regex
from app.extractors import edital_score, extract_text, extract_zip, is_obvious_annex, select_excerpts

SAMPLE = """
EDITAL DE PREGÃO ELETRÔNICO Nº 90017/2026
Órgão: COMANDO DE POLICIAMENTO DO INTERIOR 2
UASG 160123 – Processo 23000.012345/2026-11
Objeto: contratação de serviço de portaria.
A sessão pública realizar-se-á em 06/01/2027 às 09h30 (horário de Brasília).
Valor mensal estimado: R$ 10.000,00. Valor global estimado: R$ 120.000,00.
Prazo de vigência de 12 meses. Modo de disputa: aberto.
Plataforma: Compras.gov.br. Orçamento sigiloso: não.
Vistoria obrigatória dos locais. Exclusividade para ME/EPP.
"""


class TestRegexFallback(unittest.TestCase):
    def test_encontra_campos_principais(self):
        data, conf, _ev, flags = extract_regex(SAMPLE, "PE 90017-2026")
        self.assertEqual(str(data["num_pregao"]).replace(" ", ""), "90017/2026")
        self.assertEqual(data["data"], "06/01/2027")
        self.assertEqual(data["horario"], "09h30")
        self.assertEqual(data["valor_global"], "120.000,00")
        self.assertEqual(data["meses"], 12)
        self.assertEqual(data["servicos"], "Portaria")
        self.assertTrue(flags["vistoria_obrigatoria"])
        self.assertTrue(flags["exclusividade_me_epp"])
        # Fallback nunca nasce com confiança alta (força revisão na validação).
        self.assertLess(conf["data"], 0.75)


class TestQuantitativoCompleto(unittest.TestCase):
    def test_encontra_no_objeto(self):
        text = ("Contratação de serviço de limpeza predial com fornecimento de mão de obra "
                "(23 postos de limpeza), para atendimento de 37 unidades pela Secretaria.")
        self.assertEqual(_quantitativo_from_text(text), "23 postos, 37 unidades")

    def test_ignora_lista_de_materiais(self):
        text = "Pacote com 100 unidades de saco plástico para lixo. Sabão em barra, pacote com 5 unidades."
        self.assertEqual(_quantitativo_from_text(text), "")


class TestPostosUnidadesRegex(unittest.TestCase):
    def test_regex_encontra_postos_e_unidades(self):
        text = ("Objeto: limpeza predial com fornecimento de mao de obra (104 postos), "
                "para 33 unidades (escolares e sede) da Secretaria de Educacao.")
        data, _c, _e, _f = extract_regex(text)
        self.assertIn("104 postos", data["observacoes"])
        self.assertIn("33 unidades", data["observacoes"])


class TestZipAndScoring(unittest.TestCase):
    def test_score_edital_principal(self):
        self.assertGreater(edital_score("19.+Edital+Completo+Publicacao+2.pdf"), edital_score("58_2026.pdf"))
        self.assertLess(edital_score("Planilha de Composição de Custos.pdf"), 0)

    def test_anexo_obvio(self):
        self.assertTrue(is_obvious_annex("Anexo II - Modelo de Declaração.docx"))
        self.assertFalse(is_obvious_annex("Pregão Eletrônico nº 01.2027 - Limpeza Sede.pdf"))

    def test_zip_extrai_e_bloqueia_zip_slip(self):
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "pacote.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("Edital.pdf", b"%PDF-fake")
                zf.writestr("../malicioso.pdf", b"x")
                zf.writestr("leia-me.txt", "ignorar")
            out = extract_zip(zp, Path(td) / "out")
            names = sorted(p.name for p in out)
            self.assertEqual(names, ["Edital.pdf", "malicioso.pdf"])  # nome achatado, dentro da pasta
            for p in out:
                self.assertTrue(str(p).startswith(str((Path(td) / "out").resolve())))


class TestDocxAndExcerpts(unittest.TestCase):
    def test_docx_texto_e_tabelas(self):
        from docx import Document

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "edital.docx"
            d = Document()
            d.add_paragraph("Pregão Eletrônico nº 125/2026")
            t = d.add_table(rows=1, cols=2)
            t.rows[0].cells[0].text = "Valor mensal"
            t.rows[0].cells[1].text = "R$ 5.000,00"
            d.save(str(p))
            result = extract_text(p)
            self.assertIn("Pregão Eletrônico", result.text)
            self.assertIn("Valor mensal | R$ 5.000,00", result.text)

    def test_pdf_paginas_e_pagina_do_trecho(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "edital.pdf"
            doc = pymupdf.open()
            page1 = doc.new_page()
            page1.insert_text((72, 72), "EDITAL DE PREGAO - CAPA")
            page2 = doc.new_page()
            page2.insert_text((72, 72), "A sessao publica sera em 20/01/2027 as 09h00.")
            doc.save(str(p))
            doc.close()
            result = extract_text(p)
            self.assertEqual(result.pages_total, 2)
            self.assertIn("<<<PAGINA 2>>>", result.text)
            data, _c, _e, flags = extract_regex(result.text, "", result.page_texts)
            self.assertEqual(data["data"], "20/01/2027")
            self.assertEqual(flags["evidencia_paginas"].get("data"), 2)

    def test_select_excerpts_respeita_limite(self):
        big = "preâmbulo " * 5000 + "valor estimado mensal R$ 10.000,00 " + "x" * 80000
        out = select_excerpts(big, max_chars=45000)
        self.assertLessEqual(len(out), 45000)
        self.assertIn("valor estimado mensal", out.lower())


if __name__ == "__main__":
    unittest.main()
