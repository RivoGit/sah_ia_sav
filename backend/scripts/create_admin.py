"""Crée une organisation et son propriétaire (premier lancement).

Usage :
    python -m scripts.create_admin --tenant "Galerie-Chic" --email admin@exemple.com --name "Prénom Nom"
Le mot de passe est demandé au clavier (jamais en argument).
"""

import argparse
import asyncio
import getpass
import re
import sys

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.models import Membership, Role, Tenant, User
from app.services import audit


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:80] or "organisation"


async def main(tenant_name: str, email: str, full_name: str, password: str, superadmin: bool) -> None:
    email = email.lower()
    async with SessionLocal() as session:
        slug = slugify(tenant_name)
        tenant = await session.scalar(select(Tenant).where(Tenant.slug == slug))
        if tenant is None:
            tenant = Tenant(name=tenant_name, slug=slug)
            session.add(tenant)
            await session.flush()
            print(f"Organisation créée : {tenant_name} ({slug})")
        else:
            print(f"Organisation existante : {tenant.name} ({slug})")

        user = await session.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                email=email,
                full_name=full_name,
                password_hash=hash_password(password),
                is_superadmin=superadmin,
            )
            session.add(user)
            await session.flush()
            print(f"Utilisateur créé : {email}")
        else:
            print(f"Utilisateur existant : {email} (mot de passe inchangé)")

        exists = await session.scalar(
            select(Membership).where(Membership.tenant_id == tenant.id, Membership.user_id == user.id)
        )
        if exists is None:
            session.add(Membership(tenant_id=tenant.id, user_id=user.id, role=Role.owner))
            print("Rôle : propriétaire")
        audit.record(session, "admin.bootstrap", tenant_id=tenant.id, user_id=user.id)
        await session.commit()
    await engine.dispose()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # accents corrects dans la console Windows
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--tenant", required=True, help="Nom de l'organisation")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="", help="Nom complet")
    parser.add_argument("--superadmin", action="store_true", help="Administrateur de la plateforme")
    args = parser.parse_args()

    pwd = getpass.getpass("Mot de passe (10 caractères minimum) : ")
    if len(pwd) < 10 or pwd != getpass.getpass("Confirmer : "):
        sys.exit("Mot de passe trop court ou confirmation différente.")
    asyncio.run(main(args.tenant, args.email, args.name, pwd, args.superadmin))
