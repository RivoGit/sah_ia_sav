"""Bons reçus en photos ou scans (JPG, PNG, TIFF…), seuls ou en plusieurs fichiers."""

import io

from PIL import Image

from app.core.config import get_settings
from app.extraction.documents import build_pdf
from tests.conftest import login
from tests.fakes import PAGE_CONTINUATION, PAGE_DE, FakeExtractor, make_pdf
from tests.test_imports import _shop, shop_server, use_extractor  # noqa: F401


def photo(index: int, fmt: str = "JPEG", mode: str = "RGB", **save) -> bytes:
    """Image que le faux lecteur reconnaît comme la page `index` (à sa largeur)."""
    width = round((200 + 50 * index) * get_settings().render_dpi / 72)
    buffer = io.BytesIO()
    Image.new(mode, (width, round(width * 1.4)), "white").save(buffer, format=fmt, **save)
    return buffer.getvalue()


async def _send(client, h, files: list[tuple[str, bytes, str]], shop_id: str):
    return await client.post(
        "/imports",
        files=[("files", f) for f in files],
        data={"shop_id": shop_id},
        headers=h,
    )


async def test_two_photos_make_one_import(client, seed, shop_server):  # noqa: F811
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    r = await _send(client, h, [("p1.jpg", photo(0), "image/jpeg"), ("p2.png", photo(1, "PNG", "RGBA"), "image/png")],
                    shop_id)
    assert r.status_code == 201, r.text
    data = (await client.get(f"/imports/{r.json()['id']}", headers=h)).json()
    assert data["filename"] == "p1.jpg + 1 autre"
    assert (data["status"], data["page_count"], data["pages_read"]) == ("done", 2, 2)
    p1, p2 = data["pages"]
    assert p1["matched_order_id"] == "1000001" and p2["match_status"] == "continuation"


async def test_multipage_tiff_and_pdf_together(client, seed, shop_server):  # noqa: F811
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    second = Image.open(io.BytesIO(photo(1)))
    tiff = photo(0, "TIFF", save_all=True, append_images=[second])
    r = await _send(client, h, [("scan.tif", tiff, "image/tiff"), ("annexe.pdf", make_pdf(1), "application/pdf")],
                    shop_id)
    assert r.status_code == 201, r.text
    assert r.json()["page_count"] == 3


async def test_unknown_file_is_refused(client, seed, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    r = await _send(client, h, [("notes.txt", b"bonjour", "text/plain")], shop_id)
    assert r.status_code == 400 and "notes.txt" in r.json()["detail"]
    r = await _send(client, h, [("p1.jpg", photo(0), "image/jpeg"), ("faux.pdf", b"%PDF-1.4 cass", "application/pdf")],
                    shop_id)
    assert r.status_code == 400 and "faux.pdf" in r.json()["detail"]


def test_photo_taken_sideways_is_straightened():
    """Une photo de téléphone tenue de travers (EXIF) est remise droite."""
    image = Image.new("RGB", (800, 600), "white")
    exif = image.getexif()
    exif[0x0112] = 6  # rotation de 90° demandée par l'appareil
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    pdf, pages = build_pdf([("photo.jpg", buffer.getvalue())], dpi=72, max_pages=10)
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    width, height = doc[0].get_size()
    doc.close()
    assert pages == 1 and height > width
