import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from app.api.deps import Context, SessionDep, require_role
from app.core.security import hash_password_async
from app.db.base import contains
from app.models import Membership, MembershipShop, Role, Shop, Tenant, User
from app.schemas.common import (
    MemberCreate,
    MemberCreatedOut,
    MemberOut,
    MemberUpdate,
    ShopChoice,
    TenantChoice,
    TenantChoices,
)
from app.services import audit, credits

router = APIRouter(prefix="/members", tags=["membres"])

ViewerCtx = Annotated[Context, Depends(require_role(Role.viewer))]
AdminCtx = Annotated[Context, Depends(require_role(Role.admin))]


def to_out(m: Membership) -> MemberOut:
    return MemberOut(
        user_id=m.user.id,
        email=m.user.email,
        full_name=m.user.full_name,
        role=m.role,
        is_active=m.is_active and m.user.is_active,
        last_login_at=m.user.last_login_at,
        created_at=m.created_at,
        all_shops=m.all_shops,
        shop_ids=[link.shop_id for link in m.shop_links],
        email_verified=m.user.email_verified_at is not None,
    )


async def get_membership(session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Membership:
    m = await session.scalar(
        select(Membership)
        .options(selectinload(Membership.user), selectinload(Membership.shop_links))
        .where(Membership.tenant_id == tenant_id, Membership.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Utilisateur introuvable")
    return m


ADMIN_ONLY_BY_PLATFORM = (
    "Seul l'administrateur de la plateforme SAH-IA peut attribuer le rôle Administrateur ou Propriétaire."
)


def check_can_grant(ctx: Context, role: Role, current: Role | None = None, mine: Role | None = None) -> None:
    """Vérifie qu'on peut donner `role` à un membre (nouveau, ou qui avait `current`).

    `mine` : son propre rôle dans l'organisation concernée, si ce n'est pas celle où l'on se trouve.

    - personne ne donne un rôle au-dessus du sien ;
    - les rôles Administrateur et Propriétaire ne sont attribués que par l'administrateur de la plateforme
      (une rétrogradation, par exemple Propriétaire → Administrateur, reste possible).
    """
    if role.level > (mine or ctx.role).level and not ctx.user.is_superadmin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Rôle supérieur au vôtre")
    promotion = current is None or role.level > current.level
    if role.level >= Role.admin.level and promotion and not ctx.user.is_superadmin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ADMIN_ONLY_BY_PLATFORM)


@router.get("", response_model=list[MemberOut])
async def list_members(ctx: ViewerCtx, session: SessionDep) -> list[MemberOut]:
    rows = await session.scalars(
        select(Membership)
        .options(selectinload(Membership.user), selectinload(Membership.shop_links))
        .where(Membership.tenant_id == ctx.tenant.id)
        .order_by(Membership.created_at)
    )
    return [to_out(m) for m in rows]


CHOICES = 50


def _tenants_for(ctx: Context):
    """Organisations où cette personne peut ajouter un utilisateur : toutes pour l'administrateur de la plateforme."""
    query = select(Tenant).where(Tenant.is_active.is_(True))
    if ctx.user.is_superadmin:
        return query
    return query.where(Tenant.id.in_(select(Membership.tenant_id).where(
        Membership.user_id == ctx.user.id, Membership.is_active.is_(True),
        Membership.role.in_([r for r in Role if r.level >= Role.admin.level]),
    )))


@router.get("/organisations", response_model=TenantChoices)
async def tenant_choices(
    ctx: AdminCtx, session: SessionDep, q: Annotated[str | None, Query(max_length=100)] = None
) -> TenantChoices:
    """Organisations proposées à la création d'un utilisateur, celle où l'on se trouve en premier."""
    query = _tenants_for(ctx)
    if words := (q or "").strip():
        query = query.where(contains(words, Tenant.name, Tenant.slug))
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    tenants = list(await session.scalars(
        query.order_by(case((Tenant.id == ctx.tenant.id, 0), else_=1), Tenant.name, Tenant.id).limit(CHOICES)
    ))
    shops: dict[uuid.UUID, list[ShopChoice]] = {t.id: [] for t in tenants}
    for shop in await session.scalars(select(Shop).where(Shop.tenant_id.in_(shops)).order_by(Shop.name)):
        shops[shop.tenant_id].append(ShopChoice(id=shop.id, name=shop.name))
    return TenantChoices(items=[TenantChoice(id=t.id, name=t.name, shops=shops[t.id]) for t in tenants], total=total)


async def _chosen_tenants(session, ctx: Context, body: MemberCreate) -> list[Tenant]:
    """Organisations demandées, après contrôle des droits dans chacune."""
    ids = list(dict.fromkeys(body.tenant_ids)) or [ctx.tenant.id]
    found = {t.id: t for t in await session.scalars(_tenants_for(ctx).where(Tenant.id.in_(ids)))}
    if len(found) != len(ids):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organisation non accessible")
    roles = dict((await session.execute(select(Membership.tenant_id, Membership.role).where(
        Membership.user_id == ctx.user.id, Membership.tenant_id.in_(ids)
    ))).all())
    for tenant_id in ids:
        check_can_grant(ctx, body.role, mine=roles.get(tenant_id))
    return [found[i] for i in ids]


@router.post("", response_model=MemberCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_member(body: MemberCreate, ctx: AdminCtx, session: SessionDep) -> MemberCreatedOut:
    """Ajoute une personne dans une ou plusieurs organisations : elle ne verra que celles-là."""
    tenants = await _chosen_tenants(session, ctx, body)
    email = body.email.lower()
    user = await session.scalar(select(User).where(User.email == email))
    existing = user is not None
    for tenant in tenants:
        try:
            await _check_user_limit(session, tenant.id, user.id if user else None)
        except HTTPException as exc:
            if tenant.id != ctx.tenant.id:
                exc.detail = f"Organisation « {tenant.name} » : {exc.detail}"
            raise
    shops = await _valid_shops(session, [t.id for t in tenants], body.shop_ids)
    if user is None:
        # Créé par un administrateur de l'organisation : l'adresse est considérée comme vérifiée.
        user = User(
            email=email,
            full_name=body.full_name,
            password_hash=await hash_password_async(body.password),
            email_verified_at=datetime.now(UTC),
        )
        session.add(user)
        await session.flush()
    else:
        already = await session.scalar(
            select(Tenant.name).join(Membership).where(
                Membership.tenant_id.in_([t.id for t in tenants]), Membership.user_id == user.id
            ).order_by(Tenant.name).limit(1)
        )
        if already is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Cet utilisateur est déjà membre" if len(tenants) == 1
                                else f"Cet utilisateur est déjà membre de « {already} »")

    for tenant in tenants:
        mine = [] if body.all_shops else [i for i, owner in shops.items() if owner == tenant.id]
        session.add(Membership(
            tenant_id=tenant.id, user_id=user.id, role=body.role, all_shops=body.all_shops,
            shop_links=[MembershipShop(shop_id=i) for i in mine],
        ))
        audit.record(
            session,
            "member.created",
            tenant_id=tenant.id,
            user_id=ctx.user.id,
            entity_type="user",
            entity_id=str(user.id),
            data={"email": email, "role": body.role.value, "all_shops": body.all_shops,
                  "shops": [str(i) for i in mine]},
        )
    await session.commit()
    member = to_out(await get_membership(session, tenants[0].id, user.id))
    return MemberCreatedOut(**member.model_dump(), existing=existing)


@router.patch("/{user_id}", response_model=MemberOut)
async def update_member(
    user_id: uuid.UUID, body: MemberUpdate, ctx: AdminCtx, session: SessionDep
) -> MemberOut:
    m = await get_membership(session, ctx.tenant.id, user_id)
    if m.role.level > ctx.role.level:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Rôle supérieur au vôtre")

    changes: dict = {}
    if body.role is not None and body.role != m.role:
        check_can_grant(ctx, body.role, m.role)
        if m.role == Role.owner and await owner_count(session, ctx.tenant.id) <= 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Il faut au moins un propriétaire")
        changes["role"] = [m.role.value, body.role.value]
        m.role = body.role
    if body.is_active is not None and body.is_active != m.is_active:
        if user_id == ctx.user.id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Vous ne pouvez pas vous désactiver")
        if body.is_active:
            await _check_user_limit(session, ctx.tenant.id, user_id)
        changes["is_active"] = body.is_active
        m.is_active = body.is_active
    if body.all_shops is not None and body.all_shops != m.all_shops:
        changes["all_shops"] = body.all_shops
        m.all_shops = body.all_shops
    if body.shop_ids is not None:
        shop_ids = list(await _valid_shops(session, [ctx.tenant.id], body.shop_ids))
        if set(shop_ids) != {link.shop_id for link in m.shop_links}:
            m.shop_links = [MembershipShop(shop_id=s) for s in shop_ids]
            changes["shops"] = [str(s) for s in shop_ids]
    if body.full_name is not None:
        m.user.full_name = body.full_name

    audit.record(
        session,
        "member.updated",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="user",
        entity_id=str(user_id),
        data=changes,
    )
    await session.commit()
    return to_out(await get_membership(session, ctx.tenant.id, user_id))


async def _check_user_limit(session, tenant_id: uuid.UUID, user_id: uuid.UUID | None = None) -> None:
    """`user_id` : la personne ajoutée, si elle a déjà un compte (elle ne compte qu'une fois par abonnement)."""
    try:
        await credits.check_limit(session, tenant_id, "users", user_id)
    except credits.LimitReached as exc:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None


async def _valid_shops(session, tenant_ids: list[uuid.UUID], shop_ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Boutiques demandées → leur organisation, qui doit être l'une de celles données."""
    ids = list(dict.fromkeys(shop_ids))
    if not ids:
        return {}
    rows = await session.execute(
        select(Shop.id, Shop.tenant_id).where(Shop.tenant_id.in_(tenant_ids), Shop.id.in_(ids))
    )
    found = dict(rows.all())
    if len(found) != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Boutique inconnue dans la liste d'accès")
    return {i: found[i] for i in ids}


async def owner_count(session, tenant_id: uuid.UUID) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(Membership)
        .where(
            Membership.tenant_id == tenant_id,
            Membership.role == Role.owner,
            Membership.is_active.is_(True),
        )
    ) or 0
