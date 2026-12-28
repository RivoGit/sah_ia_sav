import uuid
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.security import decode_session_token
from app.db.session import get_session
from app.models import Membership, Role, Tenant, User

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Session invalide ou expirée",
    headers={"WWW-Authenticate": "Bearer"},
)


@dataclass
class Context:
    """Utilisateur connecté et organisation active pour la requête."""

    user: User
    tenant: Tenant
    role: Role
    # Boutiques accessibles ; None = toutes (administrateurs, ou accès non restreint).
    shop_ids: frozenset[uuid.UUID] | None = None

    def can_see_shop(self, shop_id: uuid.UUID | None) -> bool:
        if self.shop_ids is None:
            return True
        return shop_id is not None and shop_id in self.shop_ids

    def shop_clause(self, column):
        """Condition SQL limitant une requête aux boutiques accessibles."""
        return true() if self.shop_ids is None else column.in_(self.shop_ids)


async def get_context(
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Context:
    if credentials is None:
        raise _UNAUTHORIZED
    try:
        payload = decode_session_token(credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
        tenant_id = uuid.UUID(payload["tid"])
        version = int(payload.get("ver", 0))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _UNAUTHORIZED from None

    membership = await session.scalar(
        select(Membership)
        .options(
            joinedload(Membership.user),
            joinedload(Membership.tenant),
            selectinload(Membership.shop_links),
        )
        .where(Membership.user_id == user_id, Membership.tenant_id == tenant_id)
    )
    if (
        membership is None
        or not membership.is_active
        or not membership.user.is_active
        or membership.user.token_version != version
        or not membership.tenant.is_active
    ):
        raise _UNAUTHORIZED
    restricted = not membership.all_shops and membership.role.level < Role.admin.level
    shop_ids = frozenset(link.shop_id for link in membership.shop_links) if restricted else None
    return Context(user=membership.user, tenant=membership.tenant, role=membership.role, shop_ids=shop_ids)


ContextDep = Annotated[Context, Depends(get_context)]


def require_role(minimum: Role):
    """Dépendance : refuse si le rôle dans l'organisation active est trop faible."""

    async def _check(ctx: ContextDep) -> Context:
        if ctx.role.level < minimum.level:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Droits insuffisants")
        return ctx

    return _check


async def get_superadmin(ctx: ContextDep) -> Context:
    if not ctx.user.is_superadmin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Réservé à l'administrateur de la plateforme")
    return ctx


SuperadminCtx = Annotated[Context, Depends(get_superadmin)]


def require_verified(ctx: Context) -> None:
    """Consommer des crédits exige une adresse e-mail confirmée."""
    if ctx.user.email_verified_at is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Confirmez d'abord votre adresse e-mail (lien reçu à l'inscription).",
        )


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
