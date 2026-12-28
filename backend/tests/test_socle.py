from tests.conftest import PASSWORD, login


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


async def test_login_wrong_password(client, seed):
    r = await client.post("/auth/login", json={"email": "owner@galerie-a.fr", "password": "faux"})
    assert r.status_code == 401
    r = await client.post("/auth/login", json={"email": "inconnu@galerie-a.fr", "password": "faux"})
    assert r.status_code == 401


async def test_me_requires_token(client, seed):
    assert (await client.get("/auth/me")).status_code == 401
    r = await client.get("/auth/me", headers={"Authorization": "Bearer nimportequoi"})
    assert r.status_code == 401


async def test_login_and_me(client, seed):
    headers = await login(client, "OWNER@galerie-a.fr")  # e-mail insensible à la casse
    r = await client.get("/auth/me", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["email"] == "owner@galerie-a.fr"
    assert body["tenant"]["slug"] == "galerie-a"
    assert body["role"] == "owner"
    assert {m["tenant"]["slug"] for m in body["memberships"]} == {"galerie-a", "boutique-b"}


async def test_switch_tenant_changes_role(client, seed):
    headers = await login(client, "owner@galerie-a.fr")
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=headers)
    assert r.status_code == 200
    headers_b = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = (await client.get("/auth/me", headers=headers_b)).json()
    assert me["tenant"]["slug"] == "boutique-b"
    assert me["role"] == "agent"

    agent = await login(client, "agent@galerie-a.fr")
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=agent)
    assert r.status_code == 403


async def test_members_are_isolated_by_tenant(client, seed):
    owner = await login(client, "owner@galerie-a.fr")
    emails = {m["email"] for m in (await client.get("/members", headers=owner)).json()}
    assert emails == {"owner@galerie-a.fr", "agent@galerie-a.fr"}

    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=owner)
    headers_b = {"Authorization": f"Bearer {r.json()['access_token']}"}
    emails_b = {m["email"] for m in (await client.get("/members", headers=headers_b)).json()}
    assert emails_b == {"owner@galerie-a.fr"}


async def test_agent_cannot_create_member(client, seed):
    agent = await login(client, "agent@galerie-a.fr")
    r = await client.post(
        "/members", json={"email": "x@galerie-a.fr", "password": PASSWORD}, headers=agent
    )
    assert r.status_code == 403


async def test_owner_creates_member_who_can_login(client, seed):
    owner = await login(client, "owner@galerie-a.fr")
    r = await client.post(
        "/members",
        json={"email": "New@Galerie-A.fr", "full_name": "Nouveau", "role": "viewer", "password": PASSWORD},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    assert r.json()["email"] == "new@galerie-a.fr"
    dup = await client.post(
        "/members", json={"email": "new@galerie-a.fr", "password": PASSWORD}, headers=owner
    )
    assert dup.status_code == 409
    viewer = await login(client, "new@galerie-a.fr")
    assert (await client.get("/auth/me", headers=viewer)).json()["role"] == "viewer"


async def test_last_owner_cannot_be_demoted_and_self_disable_refused(client, seed):
    owner = await login(client, "owner@galerie-a.fr")
    r = await client.patch(f"/members/{seed['owner']}", json={"role": "admin"}, headers=owner)
    assert r.status_code == 400
    r = await client.patch(f"/members/{seed['owner']}", json={"is_active": False}, headers=owner)
    assert r.status_code == 400


async def test_disabled_member_loses_access(client, seed):
    owner = await login(client, "owner@galerie-a.fr")
    agent = await login(client, "agent@galerie-a.fr")
    r = await client.patch(f"/members/{seed['agent']}", json={"is_active": False}, headers=owner)
    assert r.status_code == 200
    assert (await client.get("/auth/me", headers=agent)).status_code == 401


async def test_change_password(client, seed):
    agent = await login(client, "agent@galerie-a.fr")
    r = await client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "Nouveau-Mot-De-Passe-1"},
        headers=agent,
    )
    assert r.status_code == 200
    r = await client.post(
        "/auth/login", json={"email": "agent@galerie-a.fr", "password": "Nouveau-Mot-De-Passe-1"}
    )
    assert r.status_code == 200
