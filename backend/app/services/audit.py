import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, ImportBatch


def numbers_of(data: dict | None) -> str | None:
    """Commandes citées par une ligne : « |#identifiant|RÉFÉRENCE| »."""
    data = data or {}
    items = [data, *(data.get("orders") or [] if isinstance(data.get("orders"), list) else [])]
    ids = [str(i.get("order_id")) for i in items if i.get("order_id")]
    refs = [str(i.get("reference")).upper() for i in items if i.get("reference")]
    found = list(dict.fromkeys([f"#{i}" for i in ids] + refs))
    return f"|{'|'.join(found)}|" if found else None


def record(
    session: AsyncSession,
    action: str,
    *,
    tenant_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    data: dict | None = None,
    ip_address: str | None = None,
    batch: ImportBatch | None = None,
) -> None:
    """Ajoute une entrée au journal ; elle est écrite au prochain commit de la session.

    `batch` : bon concerné. Son nom, sa boutique et les commandes citées sont recopiés pour l'historique.
    """
    if batch is not None:
        entity_type, entity_id = "import", str(batch.id)
    session.add(
        AuditLog(
            action=action,
            tenant_id=tenant_id,
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            data=data,
            ip_address=ip_address,
            import_id=batch.id if batch else None,
            filename=batch.filename if batch else None,
            shop_id=batch.shop_id if batch else None,
            numbers=numbers_of(data) if batch else None,
        )
    )
