"""Étape F : changer le statut des commandes validées dans la boutique.

Seules les commandes validées à la revue sont traitées. Juste avant d'écrire,
le statut actuel est relu dans la boutique :
- déjà au statut cible → rien n'est envoyé ;
- statut modifié depuis la décision (par quelqu'un d'autre) → rien n'est
  envoyé et la validation est annulée, pour qu'un humain revoie la commande ;
- sinon le nouveau statut est ajouté à l'historique de la commande.

L'essai à blanc fait les mêmes lectures sans rien écrire.
"""

import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ConnectorError, ShopConnector
from app.models import ApplyResult, DecisionState, ImportBatch, ImportPage, Shop
from app.services import queue
from app.services.decisions import decide_import, target_status

@dataclass
class ApplyLine:
    position: int
    page_numbers: list[int]
    order_id: str | None
    reference: str | None
    action: str  # would_change | changed | already | state_changed | failed
    from_status_id: int | None = None
    to_status_id: int | None = None
    message: str = ""
    names: dict = field(default_factory=dict, repr=False)

    def out(self) -> dict:
        data = asdict(self)
        data.pop("names")
        data["from_status_name"] = self.names.get(self.from_status_id)
        data["to_status_name"] = self.names.get(self.to_status_id)
        return data


def _name(names: dict[int, str], state_id: int | None) -> str:
    return f"« {names[state_id]} »" if state_id in names else f"#{state_id}"


def _fail(order, message: str) -> None:
    """Garde l'échec sur la commande et l'affiche en tête de ses motifs."""
    previous = order.apply_message
    order.apply_result, order.apply_message = ApplyResult.failed, message
    order.reasons = [message] + [r for r in order.reasons if r != previous]


def _snapshot_state(batch: ImportBatch, page_number: int, state_id: int | None) -> None:
    page: ImportPage | None = next((p for p in batch.pages if p.page_number == page_number), None)
    if page is None or not page.match_details or not page.match_details.get("order"):
        return
    details = dict(page.match_details)
    details["order"] = {**details["order"], "current_state_id": state_id}
    page.match_details = details


async def apply_import(
    session: AsyncSession,
    batch: ImportBatch,
    shop: Shop,
    connector: ShopConnector,
    *,
    user_id: uuid.UUID,
    names: dict[int, str],
    dry_run: bool,
) -> list[dict]:
    lines: list[ApplyLine] = []
    reset = False
    for order in [o for o in batch.orders if o.state == DecisionState.approved]:
        line = ApplyLine(order.position, order.page_numbers, order.matched_order_id, order.matched_reference,
                         "failed", order.current_status_id, order.target_status_id, names=names)
        lines.append(line)
        # Repousse l'échéance de la réservation et rend la connexion pendant l'appel à la boutique.
        batch.busy_until = queue.now() + queue.APPLY_LEASE
        await session.commit()

        if target_status(shop, order.outcome) != order.target_status_id or order.target_status_id is None:
            line.message = "Le statut cible a changé dans les réglages de la boutique : recalculez les décisions."
            continue
        try:
            live = await connector.get_order_state(order.matched_order_id or "")
        except ConnectorError as exc:
            line.message = str(exc)
            if not dry_run:
                _fail(order, f"Échec : {exc}")
                await session.commit()
            continue
        line.from_status_id = live

        if live is None:
            line.message = "Commande introuvable dans la boutique."
            if not dry_run:
                _fail(order, f"Échec : {line.message}")
                await session.commit()
            continue

        if live == order.target_status_id:
            line.action = "already"
            line.message = f"Déjà au statut {_name(names, live)} : rien à envoyer."
            if not dry_run:
                order.reasons = [r for r in order.reasons if r != order.apply_message]
                order.state, order.apply_result = DecisionState.applied, ApplyResult.already
                order.current_status_id = live
                order.apply_message = line.message
                order.applied_at, order.applied_by = datetime.now(UTC), user_id
                await session.commit()
            continue

        if order.current_status_id is not None and live != order.current_status_id:
            line.action = "state_changed"
            line.message = (
                f"Statut modifié dans la boutique depuis la décision ({_name(names, order.current_status_id)} → "
                f"{_name(names, live)}) : validation annulée, à revoir."
            )
            if not dry_run:
                # La validation portait sur un autre état de la commande : un humain doit revoir.
                order.review = order.forced_outcome = order.reviewed_by = order.reviewed_at = None
                order.apply_result, order.apply_message = ApplyResult.state_changed, line.message
                _snapshot_state(batch, order.page_numbers[0], live)
                reset = True
                await session.commit()
            continue

        if dry_run:
            line.action = "would_change"
            line.message = f"{_name(names, live)} → {_name(names, order.target_status_id)}"
            continue

        try:
            history = await connector.set_order_state(
                order.matched_order_id or "", order.target_status_id, notify_customer=shop.notify_customer
            )
        except ConnectorError as exc:
            line.message = str(exc)
            _fail(order, f"Échec : {exc}")
            await session.commit()
            continue
        line.action = "changed"
        line.message = f"{_name(names, live)} → {_name(names, order.target_status_id)}"
        order.reasons = [r for r in order.reasons if r != order.apply_message]
        order.state, order.apply_result = DecisionState.applied, ApplyResult.applied
        order.current_status_id = live  # statut juste avant le changement
        order.apply_message = f"Statut changé : {line.message}."
        order.applied_at, order.applied_by, order.history_id = datetime.now(UTC), user_id, history
        _snapshot_state(batch, order.page_numbers[0], order.target_status_id)
        await session.commit()

    if reset:
        await decide_import(session, batch, shop)
        await session.commit()
    return [line.out() for line in lines]
