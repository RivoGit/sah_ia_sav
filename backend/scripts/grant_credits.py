"""Offre des crédits à une organisation (développement, geste commercial).

Usage :
    python -m scripts.grant_credits --tenant galerie-chic --amount 10000 --note "Développement"
(--tenant accepte l'identifiant court « slug » ou le nom de l'organisation.)
"""

import argparse
import asyncio
import sys

from sqlalchemy import or_, select

from app.db.session import SessionLocal, engine
from app.models import CreditSource, Tenant
from app.services import audit, credits


async def main(tenant_key: str, amount: int, note: str) -> int:
    async with SessionLocal() as session:
        tenant = await session.scalar(select(Tenant).where(or_(Tenant.slug == tenant_key, Tenant.name == tenant_key)))
        if tenant is None:
            print(f"Organisation introuvable : {tenant_key}", file=sys.stderr)
            return 1
        await credits.get_subscription(session, tenant.id)
        await credits.grant(session, tenant.id, amount, CreditSource.manual, note=note)
        audit.record(session, "admin.credits_granted", tenant_id=tenant.id, data={"amount": amount, "note": note})
        await session.commit()
        print(f"{amount} crédits offerts à {tenant.name}. Solde : {await credits.balance(session, tenant.id)}")
    await engine.dispose()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--amount", type=int, required=True)
    parser.add_argument("--note", default="Crédits offerts")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.tenant, args.amount, args.note)))
