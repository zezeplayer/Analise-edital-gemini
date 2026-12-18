import hashlib
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import app.db as db_module
from app import history
from app.config import Settings


def fake_item(iid=1, launched_at=None, **data_over):
    data = {"num_pregao": "90017/2026", "orgao": "Polícia Militar", "data": "06/01/2027",
            "valor_global": 167761.5}
    data.update(data_over)
    return {
        "id": iid, "filename": "edital-teste.pdf", "file_hash": f"hash{iid}",
        "status": "launched", "sheet_row": 22,
        "launched_at": launched_at or datetime.now().astimezone().isoformat(),
        "launch_type": "automatico",
        "data": data,
        "confidence": {k: 0.97 for k in data},
        "evidence": {"num_pregao": "PE 90017/2026"},
        "alerts": [], "flags": {"confianca_geral": 97, "checagens": {}},
    }


class TestHistoryFile(unittest.TestCase):
    def test_append_leitura_e_filtros(self):
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(base_dir=Path(td), data_dir=Path(td))
            now = datetime.now().astimezone()
            yesterday = (now - timedelta(days=1)).isoformat()
            self.assertTrue(history.append_history(fake_item(1, now.isoformat()), "automatico", settings))
            self.assertTrue(history.append_history(fake_item(2, yesterday), "manual", settings))
            # duplicado por id/hash não entra de novo
            self.assertFalse(history.append_history(fake_item(1, now.isoformat()), "automatico", settings))

            tudo = history.read_history(settings, period="tudo")
            self.assertEqual(len(tudo), 2)
            self.assertEqual(tudo[0]["tipo"], "automatico")
            self.assertEqual(tudo[0]["confianca_geral"], 97)
            self.assertEqual(len(history.read_history(settings, period="hoje")), 1)
            self.assertEqual(len(history.read_history(settings, period="ontem")), 1)
            self.assertEqual(len(history.read_history(settings, period="tudo", query="polícia")), 2)
            self.assertEqual(len(history.read_history(settings, period="tudo", query="inexistente")), 0)
            month_file = history.history_dir(settings) / f"{now:%Y-%m}.jsonl"
            self.assertTrue(month_file.exists())

    def test_exclusao_remove_so_do_arquivo_e_backfill_nao_recria(self):
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(base_dir=Path(td), data_dir=Path(td))
            src = Path(td) / "edital.pdf"
            src.write_bytes(b"pdf-de-teste")
            file_hash = hashlib.sha256(src.read_bytes()).hexdigest()
            with mock.patch.object(db_module, "get_settings", return_value=settings):
                db_module.init_db()
                item_id, created = db_module.create_item(file_hash, "edital.pdf", "upload", src)
                self.assertTrue(created)
                item = fake_item(item_id)
                item["file_hash"] = file_hash
                item["filename"] = "edital.pdf"
                item["launched_at"] = datetime.now().astimezone().isoformat()
                db_module.update_item(item_id, status="launched", data=item["data"],
                                      confidence=item["confidence"], evidence=item["evidence"],
                                      flags=item["flags"], alerts=[], sheet_row=22,
                                      launched_at=item["launched_at"], launch_type="automatico")
                self.assertEqual(history.backfill_history(settings), 1)
                self.assertEqual(len(history.read_history(settings)), 1)

                self.assertEqual(history.delete_history_records([item_id], settings), 1)
                self.assertEqual(history.read_history(settings), [])
                # backfill respeita a exclusão (não recria do banco)
                self.assertEqual(history.backfill_history(settings), 0)
                self.assertEqual(history.read_history(settings), [])

    def test_backfill_concorrente_nao_duplica(self):
        # Regressão: a limpeza diária (thread) e o GET /api/history chamam o
        # backfill ao mesmo tempo; o check-append precisa ser atômico.
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(base_dir=Path(td), data_dir=Path(td))
            item_ids = []
            with mock.patch.object(db_module, "get_settings", return_value=settings):
                db_module.init_db()
                for i in range(3):
                    src = Path(td) / f"edital{i}.pdf"
                    src.write_bytes(f"pdf-{i}".encode())
                    fh = hashlib.sha256(src.read_bytes()).hexdigest()
                    item_id, created = db_module.create_item(fh, f"edital{i}.pdf", "upload", src)
                    self.assertTrue(created)
                    item = fake_item(item_id)
                    item["file_hash"] = fh
                    item["filename"] = f"edital{i}.pdf"
                    db_module.update_item(item_id, status="launched", data=item["data"],
                                          confidence=item["confidence"], evidence=item["evidence"],
                                          flags=item["flags"], alerts=[], sheet_row=22,
                                          launched_at=item["launched_at"], launch_type="automatico")
                    item_ids.append(item_id)
                threads = [threading.Thread(target=history.backfill_history, args=(settings,))
                           for _ in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            records = history.read_history(settings)
            self.assertEqual(sorted(r["id"] for r in records), sorted(item_ids))


if __name__ == "__main__":
    unittest.main()
