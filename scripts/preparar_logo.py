"""Gera os assets da logo do painel a partir dos arquivos originais no Desktop:
- 'Opção 7 - Tigre corporativo@1x.png' (horizontal, fundo navy)
  -> app/templates/assets/logo-horizontal.png (fundo transparente, recortada)
- 'Opção 6 - Tigre brasão@1x.png' (quadrada, fundo branco)
  -> app/templates/assets/logo-shield.png (só o escudo, transparente, p/ favicon)
Uso: .venv\\Scripts\\python.exe scripts\\preparar_logo.py
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "app" / "templates" / "assets"
DESKTOP = Path.home() / "Desktop"


def _transparent_bg(img: Image.Image, tolerance: float = 42.0) -> Image.Image:
    """Torna transparente a cor dos cantos (fundo) da imagem."""
    img = img.convert("RGBA")
    w, h = img.size
    corners = [img.getpixel((0, 0)), img.getpixel((w - 1, 0)),
               img.getpixel((0, h - 1)), img.getpixel((w - 1, h - 1))]
    bg = tuple(sum(c[i] for c in corners) / 4 for i in range(3))
    px = img.load()
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            dist = ((r - bg[0]) ** 2 + (g - bg[1]) ** 2 + (b - bg[2]) ** 2) ** 0.5
            if dist < tolerance:
                px[x, y] = (r, g, b, 0)
    return img


def _crop_content(img: Image.Image, pad: int = 12, height_fraction: float = 1.0) -> Image.Image:
    bbox = img.getbbox()  # caixa do conteúdo não-transparente
    if not bbox:
        return img
    x0, y0, x1, y1 = bbox
    y1 = int(y0 + (y1 - y0) * height_fraction)
    x0 = max(0, x0 - pad); y0 = max(0, y0 - pad)
    x1 = min(img.width, x1 + pad); y1 = min(img.height, y1 + pad)
    return img.crop((x0, y0, x1, y1))


def _find(pattern: str) -> Path:
    matches = sorted(DESKTOP.glob(pattern))
    if not matches:
        raise FileNotFoundError(f"Logo não encontrada no Desktop: {pattern}")
    return matches[0]


def main():
    ASSETS.mkdir(parents=True, exist_ok=True)

    horizontal = _transparent_bg(Image.open(_find("Op*7*.png")))
    horizontal = _crop_content(horizontal, pad=10)
    horizontal.thumbnail((640, 640), Image.LANCZOS)
    out_h = ASSETS / "logo-horizontal.png"
    horizontal.save(out_h, optimize=True)
    print(f"{out_h} | {horizontal.width}x{horizontal.height}")

    shield = _transparent_bg(Image.open(_find("Op*6*.png")))
    shield = _crop_content(shield, pad=8, height_fraction=0.64)  # só o brasão (sem o texto abaixo)
    shield.thumbnail((256, 256), Image.LANCZOS)
    out_s = ASSETS / "logo-shield.png"
    shield.save(out_s, optimize=True)
    print(f"{out_s} | {shield.width}x{shield.height}")


if __name__ == "__main__":
    main()
