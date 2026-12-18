import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.extractors import sha256_of
from app.stats import build_stats
from app.watcher import count_pending

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def item(status, created_h=0, launched_h=None, updated_h=0, launch_type=""):
    def iso(hours_ago):
        return (NOW - timedelta(hours=hours_ago)).isoformat()

    return {
        "status": status,
        "created_at": iso(created_h),
        "updated_at": iso(updated_h),
        "launched_at": iso(launched_h) if launched_h is not None else "",
        "launch_type": launch_type,
    }


class TestStats(unittest.TestCase):
    def test_contagens_e_series(self):
        items = [
            item("launched", created_h=30, launched_h=29),   # ontem
            item("launched", created_h=2, launched_h=1, launch_type="automatico"),  # hoje auto, revisão 1h
            item("needs_review", created_h=1),
            item("error", created_h=3, updated_h=1),         # falha nas últimas 24h
            item("processing", created_h=0.1),
        ]
        st = build_stats(items, now=NOW)
        self.assertEqual(st["lancados_hoje"], 1)
        self.assertEqual(st["lancados_ontem"], 1)
        self.assertEqual(st["delta_hoje"], 0)
        self.assertEqual(st["aguardando_revisao"], 1)
        self.assertEqual(st["processando"], 1)
        self.assertEqual(st["falhas_24h"], 1)
        self.assertEqual(st["falhas_7d"], 1)
        self.assertEqual(st["lancados_hoje_automaticos"], 1)
        self.assertEqual(st["lancados_hoje_manuais"], 0)
        self.assertEqual(st["tempo_medio_revisao_seg"], 3600)  # média de 1h e 1h
        self.assertEqual(len(st["series_14d"]), 14)
        self.assertEqual(st["series_14d"][-1]["lancados"], 1)


class TestCountPending(unittest.TestCase):
    def test_conta_apenas_nao_recebidos(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            known_file = root / "edital-conhecido.pdf"
            known_file.write_bytes(b"conhecido")
            (root / "edital-novo.pdf").write_bytes(b"novo")
            (root / "Anexo II - Modelo de Declaracao.docx").write_bytes(b"anexo")
            (root / "custos.xlsx").write_bytes(b"planilha")
            result = count_pending(root, {sha256_of(known_file)})
            self.assertEqual(result["pending"], 1)
            self.assertEqual(result["considered"], 2)
            self.assertEqual(result["skipped_annex"], 1)
            self.assertEqual(result["skipped"], 1)


if __name__ == "__main__":
    unittest.main()
