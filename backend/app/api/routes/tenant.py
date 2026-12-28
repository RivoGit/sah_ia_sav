from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import Context, ContextDep, SessionDep, require_role
from app.models import Role, Tenant
from app.schemas.common import TenantOut, TenantUpdate
from app.services import audit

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
