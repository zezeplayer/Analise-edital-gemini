import json
from pathlib import Path

from app.backups import run_full_backup
from app.config import get_settings


def main():
    settings = get_settings()
    manifest = run_full_backup(settings, trigger="manual-backup.ps1")
    data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    print(f"Backup completo concluido: {manifest}")
    for item in data.get("artefatos", []):
        print(f"  {item['arquivo']}  ({item['bytes']} bytes)")
    if data.get("banco_counts"):
        print(f"  Banco (status): {data['banco_counts']}")
    if data.get("planilha"):
        print(f"  Planilha: aba '{data['planilha'].get('aba_titulo')}' — {data['planilha'].get('linhas_total_exportadas')} linhas")
    if data.get("planilha_erro"):
        print(f"  AVISO planilha: {data['planilha_erro']}")
    if data.get("avisos"):
        for aviso in data["avisos"]:
            print(f"  AVISO: {aviso}")


if __name__ == "__main__":
    main()
