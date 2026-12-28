from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import Context, ContextDep, SessionDep, require_role
from app.api.routes.billing import OwnerCtx
from app.models import Membership, Role, Tenant
from app.schemas.common import TenantOut, TenantUpdate
from app.services import accounts, audit, credits

router = APIRouter(prefix="/tenant", tags=["organisation"])


@router.get("", response_model=TenantOut)
async def get_tenant(ctx: ContextDep) -> Tenant:
    return ctx.tenant


@router.patch("", response_model=TenantOut)
async def update_tenant(
    body: TenantUpdate,
    ctx: Annotated[Context, Depends(require_role(Role.admin))],
    session: SessionDep,
) -> Tenant:
    tenant = await session.get(Tenant, ctx.tenant.id)
    assert tenant is not None
    audit.record(
        session,
        "tenant.updated",
        tenant_id=tenant.id,
        user_id=ctx.user.id,
        data={"name": [tenant.name, body.name]},
    )
    tenant.name = body.name
    await session.commit()
    return tenant


@router.post("/organisations", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_organisation(body: TenantUpdate, ctx: OwnerCtx, session: SessionDep) -> Tenant:
    """Crée une organisation de plus, qui utilise le même abonnement et les mêmes crédits.

    Possible à partir de la formule Starter, dans la limite de la formule.
    """
    name = body.name.strip()
    if len(name) < 2:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Indiquez le nom de l'organisation")
    # Verrou : deux créations en même temps ne dépassent pas la limite.
    await session.execute(select(Tenant.id).where(Tenant.id == ctx.tenant.id).with_for_update())
    try:
        await credits.check_limit(session, ctx.tenant.id, "organisations")
    except credits.LimitReached as exc:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None
    tenant = Tenant(name=name, slug=await accounts.unique_slug(session, name), parent_id=ctx.tenant.id)
    session.add(tenant)
    await session.flush()
    session.add(Membership(tenant_id=tenant.id, user_id=ctx.user.id, role=Role.owner))
    audit.record(session, "tenant.created", tenant_id=tenant.id, user_id=ctx.user.id,
                 data={"parent": str(ctx.tenant.id)})
    await session.commit()
    return tenant
