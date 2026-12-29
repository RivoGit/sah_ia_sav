import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.user import Role


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TenantOut(ORMModel):
    id: uuid.UUID
    name: str
    slug: str


class TenantUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class MembershipOut(ORMModel):
    tenant: TenantOut
    role: Role


class UserOut(ORMModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    is_active: bool
    is_superadmin: bool
    last_login_at: datetime | None
    email_verified_at: datetime | None = None


class MeOut(BaseModel):
    user: UserOut
    tenant: TenantOut
    role: Role
    memberships: list[MembershipOut]


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class SwitchTenantIn(BaseModel):
    tenant_id: uuid.UUID


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=200)


class DeleteAccountIn(BaseModel):
    password: str = Field(max_length=200)


class ClosingOut(BaseModel):
    """Une organisation effacée avec le compte."""

    name: str
    imports: int
    shops: int
    disabled_accounts: int
    paid: bool


class AccountDeletionOut(BaseModel):
    """Ce que la suppression du compte ferait, avant de confirmer."""

    blockers: list[str]
    closing: list[ClosingOut]
    leaving: list[str]


class MemberOut(BaseModel):
    """Un utilisateur vu depuis l'organisation courante."""

    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: Role
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime
    # Accès aux boutiques : toutes, ou seulement celles listées (agents et lecture seule).
    all_shops: bool = True
    shop_ids: list[uuid.UUID] = []
    # False until the email address is confirmed (by its link, or approved by the platform admin).
    email_verified: bool = True


class MemberCreatedOut(MemberOut):
    # L'adresse avait déjà un compte : il est rattaché et garde son mot de passe.
    existing: bool = False


class ShopChoice(BaseModel):
    id: uuid.UUID
    name: str


class TenantChoice(BaseModel):
    """Organisation où l'on peut ajouter un utilisateur, avec ses boutiques."""

    id: uuid.UUID
    name: str
    shops: list[ShopChoice]


class TenantChoices(BaseModel):
    items: list[TenantChoice]
    total: int


class MemberCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(default="", max_length=200)
    role: Role = Role.agent
    password: str = Field(min_length=10, max_length=200)
    all_shops: bool = True
    shop_ids: list[uuid.UUID] = []
    # Organisations visibles ; vide = celle où l'on se trouve.
    tenant_ids: list[uuid.UUID] = Field(default=[], max_length=200)


class MemberUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    full_name: str | None = Field(default=None, max_length=200)
    all_shops: bool | None = None
    shop_ids: list[uuid.UUID] | None = None


class SignupIn(BaseModel):
    company: str = Field(min_length=2, max_length=200)
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)


class SignupOut(TokenOut):
    # Développement sans serveur e-mail : le lien de confirmation est renvoyé ici.
    verify_url: str | None = None


class VerifyEmailIn(BaseModel):
    token: str = Field(min_length=10, max_length=2000)


class VerificationSentOut(BaseModel):
    sent: bool
    verify_url: str | None = None
