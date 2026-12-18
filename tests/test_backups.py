import hashlib
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.backups import backup_database, backup_history, ensure_backup_dirs, last_backup_info, prune, write_manifest


class TestBackups(unittest.TestCase):
    def test_backup_database_copia_conteudo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "backups"
            ensure_backup_dirs(root)
            src = Path(td) / "editais.db"
            conn = sqlite3.connect(src)
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT)")
            conn.execute("INSERT INTO items (status) VALUES ('launched')")
            conn.commit()
            conn.close()

            dest = backup_database(src, root, "20261216_120000")
            self.assertTrue(dest.exists())
            self.assertEqual(dest.parent.name, "01-banco-de-dados")
            conn = sqlite3.connect(dest)
            rows = conn.execute("SELECT status FROM items").fetchall()
            conn.close()
            self.assertEqual(rows, [("launched",)])

    def test_prune_mantem_mais_recentes(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            for i in range(1, 6):
                (folder / f"editais_2026010{i}_120000.db").write_bytes(b"x")
            removed = prune(folder, "editais_*.db", keep=2)
            remaining = sorted(p.name for p in folder.glob("editais_*.db"))
            self.assertEqual(len(remaining), 2)
            self.assertEqual(len(removed), 3)

    def test_manifesto_com_sha256(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "backups"
            ensure_backup_dirs(root)
            artifact = root / "01-banco-de-dados" / "editais_x.db"
            artifact.write_bytes(b"conteudo-de-teste")
            manifest = write_manifest(root, "20261216_120000", "teste", [artifact], {"extra": 1})
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(data["trigger"], "teste")
            self.assertEqual(len(data["artefatos"]), 1)
            esperado = hashlib.sha256(b"conteudo-de-teste").hexdigest()
            self.assertEqual(data["artefatos"][0]["sha256"], esperado)
            self.assertTrue((root / "ULTIMO_BACKUP.txt").exists())
            self.assertTrue((root / "LEA-ME.md").exists())

    def test_backup_history_zipa_jsonl(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "backups"
            ensure_backup_dirs(root)
            self.assertTrue((root / "07-historico").is_dir())
            hist = Path(td) / "historico"
            hist.mkdir()
            (hist / "2026-12.jsonl").write_bytes(b'{"id": 1}\n')
            dest = backup_history(Path(td), root, "20261218_120000")
            self.assertEqual(dest.parent.name, "07-historico")
            with zipfile.ZipFile(dest) as zf:
                self.assertEqual(zf.read("2026-12.jsonl").decode("utf-8"), '{"id": 1}\n')
            self.assertIsNone(backup_history(Path(td) / "vazio", root, "20261218_120000"))


class TestLastBackupInfo(unittest.TestCase):
    def test_le_ultimo_backup_e_ausencia(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertIsNone(last_backup_info(root))
            (root / "ULTIMO_BACKUP.txt").write_text(
                "2026-12-17T10:00:00-03:00 | trigger=manual | manifesto=manifesto_20261217_100000.json | artefatos=3\n",
                encoding="utf-8")
            info = last_backup_info(root)
            self.assertEqual(info["ultimo_backup_em"], "2026-12-17T10:00:00-03:00")
            self.assertEqual(info["manifesto"], "manifesto_20261217_100000.json")


if __name__ == "__main__":
    unittest.main()
