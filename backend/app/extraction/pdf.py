"""Découpage d'un PDF en images de pages (pypdfium2, licence Apache/BSD)."""

import io
from pathlib import Path

import pypdfium2 as pdfium


# Une page A4 à 200 dpi fait 2 340 pixels de haut. Une page aux dimensions démesurées est réduite.
MAX_SIDE = 5000


class PdfError(ValueError):
    pass


def page_count(pdf_path: Path) -> int:
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
    except pdfium.PdfiumError as exc:
        raise PdfError("Fichier PDF illisible ou protégé par mot de passe.") from exc
    try:
        return len(doc)
    finally:
        doc.close()


def render_pages(pdf_path: Path, out_dir: Path, dpi: int) -> list[Path]:
    """Écrit une image JPEG par page et renvoie leurs chemins, dans l'ordre."""
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    paths = []
    try:
        for index in range(len(doc)):
            page = doc[index]
            scale = min(dpi / 72, MAX_SIDE / max(*page.get_size(), 1))
            image = page.render(scale=scale).to_pil().convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=85, optimize=True)
            path = out_dir / f"page-{index + 1:03d}.jpg"
            path.write_bytes(buffer.getvalue())
            paths.append(path)
            page.close()
    finally:
        doc.close()
    return paths


def right_zoom(jpeg: bytes) -> bytes:
    """Moitié droite de la page (EAN, quantités, marques manuscrites), pour une lecture plus fine.

    Les modèles de vision réduisent une page entière à environ 768 pixels de large :
    l'écriture manuscrite y devient difficile à lire. Ce recadrage la montre deux fois plus grande.
    """
    from PIL import Image

    image = Image.open(io.BytesIO(jpeg))
    width, height = image.size
    crop = image.crop((int(width * 0.45), int(height * 0.08), width, int(height * 0.92)))
    buffer = io.BytesIO()
    crop.convert("RGB").save(buffer, format="JPEG", quality=88, optimize=True)
    return buffer.getvalue()
