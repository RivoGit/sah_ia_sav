import uuid
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.api.deps import ContextDep, SessionDep, client_ip
from app.billing.stripe import StripeError
from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    decode_email_token,
    hash_password,
    hash_password_async,
    verify_password_async,
)
from app.models import Membership, Tenant, User
from app.schemas.common import (
    AccountDeletionOut,
    ChangePasswordIn,
    ClosingOut,
    DeleteAccountIn,
    LoginIn,
    MembershipOut,
    MeOut,
    SignupIn,
    SignupOut,
    SwitchTenantIn,
    TenantOut,
    TokenOut,
    UserOut,
    VerificationSentOut,
    VerifyEmailIn,
)
from app.services import account_deletion, accounts, audit, limits, platform

router = APIRouter(prefix="/auth", tags=["auth"])

# Hash factice : la vérification prend le même temps que l'utilisateur existe ou non.
_DUMMY_HASH = hash_password("mot-de-passe-factice-pour-le-timing")


# Essais de mot de passe acceptés par quart d'heure. La première limite vise un compte depuis une adresse ;
# les autres, les attaques réparties (un seul compte, ou une seule adresse).
LOGIN_WINDOW = 15 * 60
LOGIN_SAME = 8
LOGIN_ACCOUNT = 50
LOGIN_ADDRESS = 60
TOO_MANY = "Trop d'essais : réessayez dans quelques minutes"


async def _count_attempt(session, request: Request, email: str) -> list[str]:
    """Compte cet essai avant de vérifier le mot de passe ; renvoie de quoi l'annuler s'il est bon."""
    ip = client_ip(request) or "?"
    rules = [(f"login:{ip}:{email}", LOGIN_SAME), (f"login-account:{email}", LOGIN_ACCOUNT),
             (f"login-ip:{ip}", LOGIN_ADDRESS)]
    for key, limit in rules:
        if not await limits.hit(session, key, limit, LOGIN_WINDOW):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, TOO_MANY, {"Retry-After": str(LOGIN_WINDOW)})
    return [key for key, _ in rules]


def _active_memberships(user: User) -> list[Membership]:
    return sorted(
        (m for m in user.memberships if m.is_active and m.tenant.is_active),
        key=lambda m: m.created_at,
    )


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, session: SessionDep, request: Request) -> TokenOut:
    attempt = await _count_attempt(session, request, body.email.lower())
    user = await session.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(Membership.tenant))
        .where(User.email == body.email.lower())
    )
    await session.commit()  # rend la connexion pendant le calcul
    if user is None:
        await verify_password_async(body.password, _DUMMY_HASH)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "E-mail ou mot de passe incorrect")
    if not await verify_password_async(body.password, user.password_hash) or not user.is_active:
        audit.record(session, "auth.login_failed", user_id=user.id, ip_address=client_ip(request))
        await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "E-mail ou mot de passe incorrect")

    memberships = _active_memberships(user)
    if not memberships:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Aucune organisation active pour ce compte")

    await limits.forgive(session, attempt)
    tenant_id = memberships[0].tenant_id
    user.last_login_at = datetime.now(UTC)
    audit.record(
        session, "auth.login", tenant_id=tenant_id, user_id=user.id, ip_address=client_ip(request)
    )
    await session.commit()
    token, expires_in = create_access_token(user.id, tenant_id, user.token_version)
    return TokenOut(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=MeOut)
async def me(ctx: ContextDep, session: SessionDep) -> MeOut:
    user = await session.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(Membership.tenant))
        .where(User.id == ctx.user.id)
    )
    assert user is not None
    return MeOut(
        user=UserOut.model_validate(user),
        tenant=TenantOut.model_validate(ctx.tenant),
        role=ctx.role,
        memberships=[MembershipOut.model_validate(m) for m in _active_memberships(user)],
    )


@router.post("/switch-tenant", response_model=TokenOut)
async def switch_tenant(body: SwitchTenantIn, ctx: ContextDep, session: SessionDep) -> TokenOut:
    membership = await session.scalar(
        select(Membership)
        .join(Tenant)
        .where(
            Membership.user_id == ctx.user.id,
            Membership.tenant_id == body.tenant_id,
            Membership.is_active.is_(True),
            Tenant.is_active.is_(True),
        )
    )
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organisation non accessible")
    token, expires_in = create_access_token(ctx.user.id, body.tenant_id, ctx.user.token_version)
    return TokenOut(access_token=token, expires_in=expires_in)


@router.post("/change-password", response_model=TokenOut)
async def change_password(
    body: ChangePasswordIn, ctx: ContextDep, session: SessionDep, request: Request
) -> TokenOut:
    """Change le mot de passe et ferme les autres sessions ; celle-ci continue avec le jeton renvoyé."""
    attempt = await _count_attempt(session, request, ctx.user.email)
    user = await session.get(User, ctx.user.id)
    assert user is not None
    if not await verify_password_async(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mot de passe actuel incorrect")
    user.password_hash = await hash_password_async(body.new_password)
    user.token_version += 1
    await limits.forgive(session, attempt)
    audit.record(session, "auth.password_changed", tenant_id=ctx.tenant.id, user_id=user.id)
    await session.commit()
    token, expires_in = create_access_token(user.id, ctx.tenant.id, user.token_version)
    return TokenOut(access_token=token, expires_in=expires_in)


@router.get("/account-deletion", response_model=AccountDeletionOut)
async def account_deletion_preview(ctx: ContextDep, session: SessionDep) -> AccountDeletionOut:
    plan = await account_deletion.prepare(session, ctx.user)
    return AccountDeletionOut(
        blockers=plan.blockers,
        closing=[ClosingOut(name=c.tenant.name, imports=c.imports, shops=c.shops,
                            disabled_accounts=len(c.accounts), paid=c.paid) for c in plan.closing],
        leaving=[t.name for t in plan.leaving],
    )


@router.post("/delete-account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(body: DeleteAccountIn, ctx: ContextDep, session: SessionDep, request: Request) -> None:
    """Efface définitivement son propre compte, après vérification du mot de passe."""
    attempt = await _count_attempt(session, request, ctx.user.email)
    user = await session.get(User, ctx.user.id)
    assert user is not None
    if not await verify_password_async(body.password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mot de passe actuel incorrect")
    await limits.forgive(session, attempt)
    try:
        await account_deletion.delete_account(session, user)
    except account_deletion.DeletionRefused as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except StripeError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{exc} Votre compte n'a pas été supprimé.") from None


@router.post("/signup", response_model=SignupOut, status_code=status.HTTP_201_CREATED)
async def signup(body: SignupIn, session: SessionDep, request: Request) -> SignupOut:
    """Crée une organisation (formule d'essai, crédits offerts) et son propriétaire."""
    general = (await platform.load(session)).general
    if not general.signup_open:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Les inscriptions sont fermées")
    if not await accounts.signup_allowed(session, client_ip(request), general.signups_per_hour):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Trop d'inscriptions : réessayez plus tard")
    if await session.scalar(select(User.id).where(User.email == body.email.lower())):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Un compte existe déjà avec cette adresse : connectez-vous."
        )
    try:
        tenant, user = await accounts.create_organisation(
            session, company=body.company, full_name=body.full_name, email=body.email, password=body.password
        )
    except IntegrityError:  # même adresse envoyée deux fois au même instant
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Un compte existe déjà avec cette adresse : connectez-vous."
        ) from None
    user.last_login_at = datetime.now(UTC)
    audit.record(session, "auth.signup", tenant_id=tenant.id, user_id=user.id,
                 data={"company": tenant.name}, ip_address=client_ip(request))
    await session.commit()
    link = await accounts.send_verification(user)
    token, expires_in = create_access_token(user.id, tenant.id)
    return SignupOut(access_token=token, expires_in=expires_in, verify_url=link)


@router.post("/verify-email", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(body: VerifyEmailIn, session: SessionDep) -> None:
    payload: dict = {}
    try:
        payload = decode_email_token(body.token)
        user = await session.get(User, uuid.UUID(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        user = None
    if user is None or user.email != payload.get("email"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Lien invalide ou expiré : demandez-en un nouveau.")
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
        audit.record(session, "auth.email_verified", user_id=user.id)
        await session.commit()


@router.post("/resend-verification", response_model=VerificationSentOut)
async def resend_verification(ctx: ContextDep, session: SessionDep) -> VerificationSentOut:
    if ctx.user.email_verified_at is not None:
        return VerificationSentOut(sent=False)
    if not await limits.hit(session, f"verify:{ctx.user.id}", 5, 3600):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, TOO_MANY)
    link = await accounts.send_verification(ctx.user)
    return VerificationSentOut(sent=link is None, verify_url=link)
