import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import Context, SessionDep, client_ip, require_role
from app.connectors import ConnectorError, ConnectorFactory, get_connector_factory
from app.core.crypto import encrypt_secret, secret_hint
from app.extraction.resolver import search_number
from app.models import Platform, Role, Shop, ShopOrderState
from app.schemas.shop import (
    ConnectionTestOut,
    FoundOrderOut,
    LookupOut,
    ShopCreate,
    ShopDetailOut,
    ShopOut,
    ShopUpdate,
    normalize_url,
)
from app.services import audit, credits
from app.services.shops import suggest_statuses

router = APIRouter(prefix="/shops", tags=["boutiques"])

ViewerCtx = Annotated[Context, Depends(require_role(Role.viewer))]
AgentCtx = Annotated[Context, Depends(require_role(Role.agent))]
AdminCtx = Annotated[Context, Depends(require_role(Role.admin))]
FactoryDep = Annotated[ConnectorFactory, Depends(get_connector_factory)]


async def _get_shop(session, ctx: Context, shop_id: uuid.UUID) -> Shop:
    shop = await session.scalar(
        select(Shop)
        .options(selectinload(Shop.states))
        .where(Shop.id == shop_id, Shop.tenant_id == ctx.tenant.id)
        .execution_options(populate_existing=True)
    )
    if shop is None or not ctx.can_see_shop(shop.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Boutique introuvable")
    return shop


def _detail(shop: Shop) -> ShopDetailOut:
    out = ShopDetailOut.model_validate(shop)
    out.suggested_total_id, out.suggested_partial_id = suggest_statuses(shop.states)
    return out


@router.get("", response_model=list[ShopOut])
async def list_shops(ctx: ViewerCtx, session: SessionDep) -> list[Shop]:
    rows = await session.scalars(
        select(Shop)
        .where(Shop.tenant_id == ctx.tenant.id, ctx.shop_clause(Shop.id))
        .order_by(Shop.created_at)
    )
    return list(rows)


@router.post("", response_model=ShopDetailOut, status_code=status.HTTP_201_CREATED)
async def create_shop(
    body: ShopCreate, ctx: AdminCtx, session: SessionDep, request: Request
) -> ShopDetailOut:
    count = await session.scalar(select(func.count()).select_from(Shop).where(Shop.tenant_id == ctx.tenant.id))
    try:
        await credits.check_limit(session, ctx.tenant.id, "shops", count or 0)
    except credits.LimitReached as exc:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None
    api_key = body.api_key.strip()
    secret = (body.api_secret or "").strip()
    shop = Shop(
        tenant_id=ctx.tenant.id,
        name=body.name.strip(),
        platform=body.platform,
        base_url=body.base_url,
        api_key_encrypted=encrypt_secret(api_key),
        api_key_hint=secret_hint(api_key),
        api_secret_encrypted=encrypt_secret(secret) if secret else None,
    )
    session.add(shop)
    await session.flush()
    audit.record(
        session,
        "shop.created",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="shop",
        entity_id=str(shop.id),
        data={"name": shop.name, "platform": shop.platform.value, "base_url": shop.base_url},
        ip_address=client_ip(request),
    )
    await session.commit()
    return _detail(await _get_shop(session, ctx, shop.id))


@router.get("/{shop_id}", response_model=ShopDetailOut)
async def get_shop(shop_id: uuid.UUID, ctx: ViewerCtx, session: SessionDep) -> ShopDetailOut:
    return _detail(await _get_shop(session, ctx, shop_id))


@router.patch("/{shop_id}", response_model=ShopDetailOut)
async def update_shop(
    shop_id: uuid.UUID, body: ShopUpdate, ctx: AdminCtx, session: SessionDep, request: Request
) -> ShopDetailOut:
    shop = await _get_shop(session, ctx, shop_id)
    data = body.model_dump(exclude_unset=True)
    changes: dict = {}

    known = {st.external_id for st in shop.states}
    for key in ("status_total_id", "status_partial_id"):
        if key in data and data[key] is not None and data[key] not in known:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Statut inconnu : importez d'abord les statuts de la boutique",
            )
    total = data.get("status_total_id", shop.status_total_id)
    partial = data.get("status_partial_id", shop.status_partial_id)
    if total is not None and total == partial:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Les statuts « total » et « partiel » doivent être différents"
        )

    if data.get("base_url"):
        try:
            data["base_url"] = normalize_url(data["base_url"], shop.platform)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    if data.get("lookup_field") and shop.platform == Platform.prestashop:
        data["lookup_field"] = data["lookup_field"].lower()
    if "api_secret" in data:
        secret = (data.pop("api_secret") or "").strip()
        if secret:
            shop.api_secret_encrypted = encrypt_secret(secret)
            shop.last_check_ok = None
            changes["api_secret"] = "remplacé"
    if "api_key" in data:
        api_key = (data.pop("api_key") or "").strip()
        if api_key:
            shop.api_key_encrypted = encrypt_secret(api_key)
            shop.api_key_hint = secret_hint(api_key)
            shop.last_check_ok = None
            changes["api_key"] = "remplacée"
    if data.get("base_url") and data["base_url"] != shop.base_url:
        shop.last_check_ok = None
    for key, value in data.items():
        if key in {"name", "base_url", "notify_customer", "is_active"} and value is None:
            continue
        old = getattr(shop, key)
        if old != value:
            changes[key] = [getattr(old, "value", old), getattr(value, "value", value)]
            setattr(shop, key, value)

    audit.record(
        session,
        "shop.updated",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="shop",
        entity_id=str(shop.id),
        data=changes,
        ip_address=client_ip(request),
    )
    await session.commit()
    return _detail(await _get_shop(session, ctx, shop_id))


@router.delete("/{shop_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_shop(
    shop_id: uuid.UUID, ctx: AdminCtx, session: SessionDep, request: Request
) -> None:
    shop = await _get_shop(session, ctx, shop_id)
    audit.record(
        session,
        "shop.deleted",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="shop",
        entity_id=str(shop.id),
        data={"name": shop.name},
        ip_address=client_ip(request),
    )
    await session.delete(shop)
    await session.commit()


@router.post("/{shop_id}/test", response_model=ConnectionTestOut)
async def test_shop(
    shop_id: uuid.UUID, ctx: AdminCtx, session: SessionDep, factory: FactoryDep
) -> ConnectionTestOut:
    shop = await _get_shop(session, ctx, shop_id)
    connector = factory(shop)
    try:
        report = await connector.test_connection()
    finally:
        await connector.aclose()
    shop.last_checked_at = datetime.now(UTC)
    shop.last_check_ok = report.ok
    shop.last_error = None if report.ok else report.message
    audit.record(
        session,
        "shop.tested",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="shop",
        entity_id=str(shop.id),
        data={"ok": report.ok, "checks": report.checks},
    )
    await session.commit()
    return ConnectionTestOut(ok=report.ok, message=report.message, checks=report.checks)


@router.post("/{shop_id}/sync-states", response_model=ShopDetailOut)
async def sync_states(
    shop_id: uuid.UUID, ctx: AdminCtx, session: SessionDep, factory: FactoryDep
) -> ShopDetailOut:
    """Relit les statuts dans la boutique : les ID diffèrent d'une boutique à l'autre."""
    shop = await _get_shop(session, ctx, shop_id)
    connector = factory(shop)
    try:
        remote = await connector.list_order_states()
    except ConnectorError as exc:
        shop.last_error = str(exc)
        await session.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    finally:
        await connector.aclose()
    if not remote:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "La boutique n'a renvoyé aucun statut")

    by_id = {st.external_id: st for st in shop.states}
    remote_ids = {r.external_id for r in remote}
    for r in remote:
        st = by_id.get(r.external_id)
        if st is None:
            st = ShopOrderState(shop_id=shop.id, external_id=r.external_id, name=r.name)
            shop.states.append(st)
        st.name, st.color, st.code = r.name[:255], r.color, r.code
        st.paid, st.shipped, st.delivered = r.paid, r.shipped, r.delivered
    for st in list(shop.states):
        if st.external_id not in remote_ids:
            shop.states.remove(st)

    # Un statut choisi qui n'existe plus dans la boutique est retiré.
    cleared = []
    for key in ("status_total_id", "status_partial_id"):
        if getattr(shop, key) is not None and getattr(shop, key) not in remote_ids:
            setattr(shop, key, None)
            cleared.append(key)
    shop.states_synced_at = datetime.now(UTC)
    shop.last_error = None
    audit.record(
        session,
        "shop.states_synced",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="shop",
        entity_id=str(shop.id),
        data={"count": len(remote), "cleared": cleared},
    )
    await session.commit()
    return _detail(await _get_shop(session, ctx, shop_id))


@router.get("/{shop_id}/lookup", response_model=LookupOut)
async def lookup_order(
    shop_id: uuid.UUID,
    ctx: AgentCtx,
    session: SessionDep,
    factory: FactoryDep,
    number: Annotated[str, Query(min_length=1, max_length=64)],
) -> LookupOut:
    """Cherche une commande par ID, référence et numéro marketplace, comme pour un bon."""
    shop = await _get_shop(session, ctx, shop_id)
    connector = factory(shop)
    try:
        search = await search_number(number.strip().lstrip("#"), shop, connector)
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    finally:
        await connector.aclose()

    names = {st.external_id: st.name for st in shop.states}
    orders = [
        FoundOrderOut(
            external_id=o.external_id,
            reference=o.reference,
            current_state_id=o.current_state_id,
            current_state_name=names.get(o.current_state_id) if o.current_state_id else None,
            total_paid=o.total_paid,
            date_add=o.date_add,
            matched_value=o.matched_value,
            strategy=strategy,
        )
        for o, strategy in search.found.values()
    ]
    if not orders:
        message = "Aucune commande trouvée avec ce numéro."
    elif len(orders) == 1:
        message = "Une commande trouvée."
    else:
        message = f"{len(orders)} commandes trouvées : la recherche n'est pas assez précise."
    return LookupOut(number=number.strip(), orders=orders, message=message, attempts=search.attempts)
