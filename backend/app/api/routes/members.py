import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import Context, SessionDep, require_role
from app.core.security import hash_password_async
from app.models import Membership, MembershipShop, Role, Shop, User
from app.schemas.common import MemberCreate, MemberOut, MemberUpdate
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


def check_can_grant(ctx: Context, role: Role, current: Role | None = None) -> None:
    """Vérifie qu'on peut donner `role` à un membre (nouveau, ou qui avait `current`).

    - personne ne donne un rôle au-dessus du sien ;
    - les rôles Administrateur et Propriétaire ne sont attribués que par l'administrateur de la plateforme
      (une rétrogradation, par exemple Propriétaire → Administrateur, reste possible).
    """
    if role.level > ctx.role.level and not ctx.user.is_superadmin:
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


@router.post("", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
async def create_member(body: MemberCreate, ctx: AdminCtx, session: SessionDep) -> MemberOut:
    check_can_grant(ctx, body.role)
    await _check_user_limit(session, ctx.tenant.id)
    shop_ids = await _valid_shops(session, ctx.tenant.id, body.shop_ids)
    email = body.email.lower()
    user = await session.scalar(select(User).where(User.email == email))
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
        exists = await session.scalar(
            select(Membership).where(
                Membership.tenant_id == ctx.tenant.id, Membership.user_id == user.id
            )
        )
        if exists is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Cet utilisateur est déjà membre")

    membership = Membership(
        tenant_id=ctx.tenant.id,
        user_id=user.id,
        role=body.role,
        all_shops=body.all_shops,
        shop_links=[MembershipShop(shop_id=s) for s in shop_ids] if not body.all_shops else [],
    )
    session.add(membership)
    audit.record(
        session,
        "member.created",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        entity_type="user",
        entity_id=str(user.id),
        data={"email": email, "role": body.role.value, "all_shops": body.all_shops,
              "shops": [str(s) for s in shop_ids]},
    )
    await session.commit()
    return to_out(await get_membership(session, ctx.tenant.id, user.id))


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
            await _check_user_limit(session, ctx.tenant.id)
        changes["is_active"] = body.is_active
        m.is_active = body.is_active
    if body.all_shops is not None and body.all_shops != m.all_shops:
        changes["all_shops"] = body.all_shops
        m.all_shops = body.all_shops
    if body.shop_ids is not None:
        shop_ids = await _valid_shops(session, ctx.tenant.id, body.shop_ids)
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


async def _check_user_limit(session, tenant_id: uuid.UUID) -> None:
    active = await session.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.tenant_id == tenant_id, Membership.is_active.is_(True))
    )
    try:
        await credits.check_limit(session, tenant_id, "users", active or 0)
    except credits.LimitReached as exc:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None


async def _valid_shops(session, tenant_id: uuid.UUID, shop_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    ids = list(dict.fromkeys(shop_ids))
    if not ids:
        return []
    found = set(await session.scalars(select(Shop.id).where(Shop.tenant_id == tenant_id, Shop.id.in_(ids))))
    if len(found) != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Boutique inconnue dans la liste d'accès")
    return ids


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
