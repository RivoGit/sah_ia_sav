"""Nouveau mot de passe pour un compte, demandé au clavier : python -m scripts.reset_password adresse@exemple.com"""

import asyncio
import getpass
import sys

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.models import User
from app.services import audit


async def main(email: str, password: str) -> None:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            sys.exit(f"Aucun compte avec l'adresse {email}")
        user.password_hash = hash_password(password)
        user.token_version += 1  # ferme les sessions ouvertes
        audit.record(session, "auth.password_reset", user_id=user.id)
        await session.commit()
    await engine.dispose()
    print(f"Mot de passe changé pour {email}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    new = getpass.getpass("Nouveau mot de passe (10 caractères minimum) : ")
    if len(new) < 10 or new != getpass.getpass("Confirmer : "):
        sys.exit("Mot de passe trop court ou confirmation différente.")
    asyncio.run(main(sys.argv[1], new))
