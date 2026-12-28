"""Bons reçus sous d'autres formes qu'un PDF : photos et scans.

Tout fichier accepté (PDF, JPG, PNG, WebP, TIFF multipage, BMP, GIF, HEIC) est assemblé, dans l'ordre
reçu, en un seul PDF : la suite (découpage en pages, lecture, revue) ne change pas.
"""

import io
import math

import pypdfium2 as pdfium
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from app.extraction.pdf import PdfError

try:  # Photos d'iPhone (HEIC/HEIF).
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIC = True
except ImportError:  # pragma: no cover - dépendance facultative
    HEIC = False

# Extensions proposées dans le sélecteur de fichiers (le contenu est vérifié, pas l'extension).
EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif"] + (
    [".heic", ".heif"] if HEIC else []
)
FORMATS = "PDF, JPG, PNG, WebP, TIFF, BMP, GIF" + (", HEIC" if HEIC else "")

# Une photo est ramenée à la taille d'une page A4 lue à la résolution de rendu (inutile d'aller au-delà).
A4_LONG_SIDE_INCHES = 11.7
# Garde-fou contre les images démesurées (« bombes de décompression »).
MAX_PIXELS = 80_000_000


class DocumentError(PdfError):
    pass


def is_pdf(content: bytes) -> bool:
    return content[:1024].lstrip().startswith(b"%PDF")


def _frames(name: str, content: bytes) -> list[Image.Image]:
    try:
        image = Image.open(io.BytesIO(content))
        too_big = image.width * image.height > MAX_PIXELS  # connu avant de décompresser
        if not too_big:
            image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise DocumentError(f"« {name} » n'est ni un PDF ni une image lisible ({FORMATS}).") from None
    if too_big:
        raise DocumentError(f"« {name} » : image trop grande.")
    # Un TIFF peut contenir plusieurs pages ; un GIF animé ne garde que sa première image.
    if image.format == "TIFF":
        return [frame.copy() for frame in ImageSequence.Iterator(image)]
    return [image]


def _page_image(image: Image.Image, dpi: int) -> Image.Image:
    image = ImageOps.exif_transpose(image)  # photo prise de travers : remise droite
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    else:
        image = image.convert("RGB")
    limit = int(A4_LONG_SIDE_INCHES * dpi)
    longest = max(image.size)
    if longest > limit:
        ratio = limit / longest
        image = image.resize(
            (max(1, math.floor(image.width * ratio)), max(1, math.floor(image.height * ratio))), Image.LANCZOS
        )
    return image


def _image_pdf(image: Image.Image, dpi: int) -> bytes:
    """Une page PDF par image, dimensionnée pour que le rendu à `dpi` redonne les mêmes pixels."""
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=dpi, quality=90)
    return buffer.getvalue()


def build_pdf(files: list[tuple[str, bytes]], *, dpi: int, max_pages: int) -> tuple[bytes, int]:
    """Assemble les fichiers en un PDF ; renvoie le PDF et son nombre de pages."""
    if not files:
        raise DocumentError("Aucun fichier reçu.")
    # Un seul PDF : gardé tel quel.
    if len(files) == 1 and is_pdf(files[0][1]):
        try:
            doc = pdfium.PdfDocument(files[0][1])
        except pdfium.PdfiumError:
            raise DocumentError(f"« {files[0][0]} » : PDF illisible ou protégé par mot de passe.") from None
        try:
            if len(doc) > max_pages:
                raise DocumentError(f"Le bon dépasse {max_pages} pages.")
            return files[0][1], len(doc)
        finally:
            doc.close()

    out = pdfium.PdfDocument.new()
    sources = []  # gardés ouverts jusqu'à l'enregistrement
    try:
        for name, content in files:
            if is_pdf(content):
                try:
                    parts = [pdfium.PdfDocument(content)]
                except pdfium.PdfiumError:
                    raise DocumentError(f"« {name} » : PDF illisible ou protégé par mot de passe.") from None
            else:
                parts = [pdfium.PdfDocument(_image_pdf(_page_image(f, dpi), dpi)) for f in _frames(name, content)]
            for part in parts:
                sources.append(part)
                out.import_pages(part)
                if len(out) > max_pages:
                    raise DocumentError(f"Le bon dépasse {max_pages} pages.")
        buffer = io.BytesIO()
        out.save(buffer)
        return buffer.getvalue(), len(out)
    finally:
        out.close()
        for part in sources:
            part.close()
