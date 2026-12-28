"""Compte administrateur de la plateforme, créé au déploiement s'il n'existe pas.

Lit ADMIN_EMAIL, ADMIN_TENANT et le mot de passe dans /secrets/admin_password. Un compte existant n'est
jamais modifié : le mot de passe changé dans l'application reste valable aux déploiements suivants.
"""

import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.models import Membership, PlanCode, Role, Subscription, SubscriptionStatus, Tenant, User
from app.services import accounts, audit


async def main() -> None:
    email = os.environ.get("ADMIN_EMAIL", "admin@sahaza-group.com").strip().lower()
    company = os.environ.get("ADMIN_TENANT", "Sahaza Group").strip()
    path = Path(os.environ.get("SECRETS_DIR", "/secrets")) / "admin_password"
    async with SessionLocal() as session:
        if await session.scalar(select(User.id).where(User.email == email)):
            print(f"Compte administrateur déjà présent : {email} (inchangé)")
        else:
            password = path.read_text(encoding="utf-8").strip()
            if len(password) < 12:
                sys.exit("Mot de passe administrateur trop court dans secrets/admin_password (12 caractères minimum)")
            tenant = Tenant(name=company, slug=await accounts.unique_slug(session, company))
            user = User(email=email, full_name="Administrateur", password_hash=hash_password(password),
                        is_superadmin=True, email_verified_at=datetime.now(UTC))
            session.add_all([tenant, user])
            await session.flush()
            session.add_all([
                Membership(tenant_id=tenant.id, user_id=user.id, role=Role.owner),
                # Organisation de l'éditeur : sans limite de boutiques, d'utilisateurs ni de crédits.
                Subscription(tenant_id=tenant.id, plan=PlanCode.business, status=SubscriptionStatus.active,
                             provider="manual"),
            ])
            audit.record(session, "admin.bootstrap", tenant_id=tenant.id, user_id=user.id)
            await session.commit()
            print(f"Compte administrateur créé : {email} (mot de passe : secrets/ACCES_ADMIN.txt)")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
