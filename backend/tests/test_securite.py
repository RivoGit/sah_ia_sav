"""Protections : essais de connexion, sessions, adresses internes, tailles, secrets, premier déploiement."""

import asyncio

import httpcore
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import func, select

from app.connectors.base import ConnectorError
from app.connectors.prestashop import PrestaShopConnector
from app.core.config import Settings, get_settings
from app.core.network import is_public, shop_client_options
from app.extraction import documents, pdf
from app.models import AuditLog, Membership, Role, Tenant, User
from app.services import audit
from scripts import bootstrap_admin, make_secrets, with_secrets
from tests.conftest import PASSWORD, login

AGENT = "agent@galerie-a.fr"


async def _try(client, password: str, email: str = AGENT) -> int:
    return (await client.post("/auth/login", json={"email": email, "password": password})).status_code


async def test_login_attempts_are_limited(client, seed):
    assert [await _try(client, "mauvais-mot-de-passe") for _ in range(8)] == [401] * 8
    r = await client.post("/auth/login", json={"email": AGENT, "password": PASSWORD},
                          headers={"Accept-Language": "en"})
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many attempts")
    assert int(r.headers["retry-after"]) > 0
    assert await _try(client, PASSWORD, "owner@galerie-a.fr") == 200  # les autres comptes ne sont pas bloqués


async def test_good_logins_do_not_count(client, seed):
    assert [await _try(client, PASSWORD) for _ in range(12)] == [200] * 12


async def test_password_change_closes_other_sessions(client, seed):
    here, elsewhere = await login(client, AGENT), await login(client, AGENT)
    r = await client.post("/auth/change-password", headers=here,
                          json={"current_password": PASSWORD, "new_password": "Nouveau-Mot-De-Passe-1"})
    assert r.status_code == 200
    assert (await client.get("/auth/me", headers=elsewhere)).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/auth/me", headers=fresh)).status_code == 200


@pytest.mark.parametrize("ip,public", [
    ("8.8.8.8", True), ("2606:4700:4700::1111", True),
    ("127.0.0.1", False), ("10.1.2.3", False), ("172.18.0.2", False), ("192.168.1.10", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False), ("::1", False), ("fd00::1", False),
    ("::ffff:127.0.0.1", False), ("::ffff:10.0.0.1", False), ("64:ff9b::7f00:1", False), ("2002:7f00:1::", False),
])
def test_internal_addresses(ip, public):
    assert is_public(ip) is public


async def test_shop_on_internal_network_is_never_called(monkeypatch):
    calls = []

    async def serve(reader, writer):
        calls.append(await reader.readline())
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        for allowed, host in ((False, "127.0.0.1"), (False, "localhost"), (True, "127.0.0.1")):
            monkeypatch.setattr(get_settings(), "allow_private_shops", allowed)
            connector = PrestaShopConnector(f"http://{host}:{port}", "CLE", timeout=5)
            try:
                await connector.get_order_state("1")
            except ConnectorError:
                pass
            finally:
                await connector.aclose()
            assert bool(calls) is allowed


async def test_guard_is_really_installed(monkeypatch):
    """httpx pourrait changer de structure interne : ce test le signalerait."""
    monkeypatch.setattr(get_settings(), "allow_private_shops", False)
    transport = shop_client_options()["transport"]
    with pytest.raises(httpcore.ConnectError, match="interne"):
        await transport._pool._network_backend.connect_tcp("127.0.0.1", 80, timeout=2)
    await transport.aclose()


async def test_headers_and_body_limit(client, seed):
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    big = b"x" * (1024 * 1024 + 1)
    assert (await client.post("/auth/login", content=big)).status_code == 413

    async def chunks():  # taille non annoncée
        for _ in range(20):
            yield b"x" * 100_000

    assert (await client.post("/auth/login", content=chunks())).status_code == 413


@pytest.mark.parametrize("change", [
    {"secret_key": "CHANGE_ME_CHANGE_ME_CHANGE_ME_CHANGE_ME"}, {"encryption_key": ""},
    {"database_url": "postgresql+asyncpg://postgres:CHANGE_ME@db/sav"},
])
def test_weak_secrets_refused_in_production(change):
    good = {"environment": "production", "secret_key": "k7" * 20, "encryption_key": "x" * 44,
            "database_url": "postgresql+asyncpg://sahia:s3cret@db/sav"}
    assert Settings(_env_file=None, **good).private_shops_allowed is False
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **(good | change))


def test_huge_pages_and_images_are_bounded(tmp_path, monkeypatch):
    doc = pdfium.PdfDocument.new()
    doc.new_page(14400, 14400)  # 5 mètres de côté : 40 000 pixels à 200 dpi
    doc.save(tmp_path / "geant.pdf")
    doc.close()
    (image,) = pdf.render_pages(tmp_path / "geant.pdf", tmp_path / "pages", 200)
    assert max(Image.open(image).size) <= pdf.MAX_SIDE
    monkeypatch.setattr(documents, "MAX_PIXELS", 100)
    Image.new("RGB", (20, 20)).save(tmp_path / "grande.png")
    with pytest.raises(documents.DocumentError, match="trop grande"):
        documents.build_pdf([("grande.png", (tmp_path / "grande.png").read_bytes())], dpi=200, max_pages=5)


def test_audit_numbers():
    data = {"order_id": "12", "orders": [{"order_id": "13", "reference": "abc"}, {"order_id": None}]}
    assert audit.numbers_of(data) == "|#12|#13|ABC|" and audit.numbers_of({"pages": 3}) is None


async def test_first_deployment(client, sessionmaker, tmp_path, monkeypatch, capsys):
    """Secrets créés une seule fois, compte administrateur prêt à l'emploi, mot de passe jamais affiché."""
    monkeypatch.setattr(make_secrets, "ROOT", tmp_path)
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_EMAIL", "Admin@Sahaza-Group.com")
    make_secrets.main()
    names = ("db_password", "secret_key", "encryption_key", "admin_password", "ACCES_ADMIN.txt", "pgadmin/pgpass")
    before = {n: (tmp_path / n).read_text(encoding="utf-8") for n in names}
    make_secrets.main()
    assert before == {n: (tmp_path / n).read_text(encoding="utf-8") for n in names}
    password = before["admin_password"]
    assert password in before["ACCES_ADMIN.txt"] and len(password) >= 20

    for name in ("DATABASE_URL", "SECRET_KEY", "ENCRYPTION_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (("DB_HOST", "db"), ("DB_USER", "sahia"), ("DB_NAME", "sahia_sav"), ("ENVIRONMENT", "production")):
        monkeypatch.setenv(name, value)
    with_secrets.load()
    settings = Settings(_env_file=None)
    assert settings.database_url == f"postgresql+asyncpg://sahia:{before['db_password']}@db:5432/sahia_sav"

    class NoEngine:
        async def dispose(self):
            pass

    monkeypatch.setattr(bootstrap_admin, "SessionLocal", sessionmaker)
    monkeypatch.setattr(bootstrap_admin, "engine", NoEngine())
    await bootstrap_admin.main()
    r = await client.post("/auth/login", json={"email": "admin@sahaza-group.com", "password": password})
    assert r.status_code == 200
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = (await client.get("/auth/me", headers=h)).json()
    assert me["user"]["is_superadmin"] and me["user"]["email_verified_at"] and me["role"] == Role.owner.value

    assert (await client.get("/billing", headers=h)).json()["unlimited"] is True

    r = await client.post("/auth/change-password", headers=h,
                          json={"current_password": password, "new_password": "Choisi-Par-Le-Client-9"})
    assert r.status_code == 200
    await bootstrap_admin.main()  # déploiement suivant : rien ne change
    assert await _try(client, "Choisi-Par-Le-Client-9", "admin@sahaza-group.com") == 200
    async with sessionmaker() as s:
        for model in (User, Tenant, Membership):
            assert await s.scalar(select(func.count()).select_from(model)) == 1
        assert await s.scalar(select(func.count()).where(AuditLog.action == "admin.bootstrap")) == 1
    assert password not in capsys.readouterr().out
