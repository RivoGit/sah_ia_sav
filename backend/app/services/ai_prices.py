"""Prix d'OpenAI tenus à jour tout seuls : vérifiés chaque mois, ou à la demande.

OpenAI ne donne pas ses prix par son API, mais publie sa page de tarifs en texte : on y lit le tableau
« Standard ». Le taux de change vient de la Banque centrale européenne. Les deux adresses sont publiques :
aucune clé n'est envoyée et rien n'est facturé.

Si la page est injoignable ou a changé de forme, les derniers prix connus restent, et on réessaie le lendemain.
Ces prix servent à l'affichage du coût par crédit ; ils ne changent ni le modèle choisi ni les formules.
"""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.extraction.models import MODELS, PRICES_DATE, USD_PER_EUR, AiModel
from app.models import PlatformSetting, User
from app.services import audit

log = logging.getLogger(__name__)

PRICES_URL = "https://developers.openai.com/api/docs/pricing.md"
RATE_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
KEY = "ai_prices"
RETRY_AFTER = timedelta(days=1)
LOOK_EVERY = 3600  # secondes entre deux « est-ce le moment ? »

TRANSPORT: httpx.AsyncBaseTransport | None = None  # remplacé dans les tests

Prices = dict[str, tuple[float, float]]  # modèle → prix par million de jetons, envoyés et reçus


class PricesUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Change:
    """Dernier changement de prix d'un modèle."""

    at: datetime
    input_usd: float  # prix d'avant
    output_usd: float


@dataclass(frozen=True)
class AiPrices:
    models: tuple[AiModel, ...]
    usd_per_eur: float
    checked_on: date
    failed: bool  # la dernière vérification n'a pas abouti
    changes: dict[str, Change]
    missing: frozenset[str]  # absents de la page de tarifs


def _from(value: dict | None) -> AiPrices:
    value = value or {}
    prices = value.get("prices") or {}
    checked = value.get("checked_at")
    return AiPrices(
        models=tuple(
            replace(m, input_usd=prices[m.id][0], output_usd=prices[m.id][1]) if m.id in prices else m for m in MODELS
        ),
        usd_per_eur=value.get("usd_per_eur") or USD_PER_EUR,
        checked_on=datetime.fromisoformat(checked).date() if checked else PRICES_DATE,
        failed=bool(value.get("failed")),
        changes={
            model: Change(datetime.fromisoformat(c["at"]), *c["before"])
            for model, c in (value.get("changes") or {}).items()
        },
        missing=frozenset(value.get("missing") or ()),
    )


async def load(session: AsyncSession) -> AiPrices:
    row = await session.get(PlatformSetting, KEY)
    return _from(row.value if row else None)


async def unseen_changes(session: AsyncSession, user: User) -> dict[str, Change]:
    """Changements de prix que cet administrateur n'a pas encore marqués comme vus."""
    row = await session.get(PlatformSetting, KEY)
    value = row.value if row else {}
    seen = (value.get("seen") or {}).get(str(user.id))
    # Compte créé après un changement : il n'y a rien à lui annoncer.
    since = datetime.fromisoformat(seen) if seen else user.created_at
    since = since if since.tzinfo else since.replace(tzinfo=UTC)
    return {model: change for model, change in _from(value).changes.items() if change.at > since}


async def mark_seen(session: AsyncSession, user: User, at: datetime) -> None:
    """`at` : date du changement affiché ; un changement plus récent sera donc encore annoncé."""
    row = await session.get(PlatformSetting, KEY, with_for_update=True, populate_existing=True)
    if row is not None:
        row.value = {**row.value, "seen": (row.value.get("seen") or {}) | {str(user.id): at.isoformat()}}
        await session.commit()


# --- Lecture des deux pages -----------------------------------------------------------------------


def parse_prices(text: str) -> Prices:
    """Prix du tableau « Standard » (contexte court). Les colonnes sont trouvées par leur titre."""
    _, found, section = text.partition("### Standard pricing data")
    prices: Prices = {}
    columns: tuple[int, int] | None = None
    for line in section.split("\n### ")[0].splitlines() if found else ():
        if not line.lstrip().startswith("|"):
            columns = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] == "Model":
            sent = next((i for i, c in enumerate(cells) if c in ("Short context input", "Input")), None)
            received = next((i for i, c in enumerate(cells) if c in ("Short context output", "Output")), None)
            columns = (sent, received) if sent and received else None
        elif columns and len(cells) > max(columns):
            pair = [re.fullmatch(r"\$(\d+(?:\.\d+)?)", cells[i].replace(",", "")) for i in columns]
            if all(pair) and all(float(m[1]) > 0 for m in pair):
                prices.setdefault(re.sub(r"\s*\(.*\)$", "", cells[0]), (float(pair[0][1]), float(pair[1][1])))
    return prices


def parse_rate(text: str) -> float:
    found = re.search(r"""currency=['"]USD['"]\s+rate=['"](\d+(?:\.\d+)?)['"]""", text)
    rate = float(found[1]) if found else 0
    if not 0.5 < rate < 2:
        raise PricesUnavailable("Taux de change illisible")
    return rate


async def _get(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    response.raise_for_status()
    return response.text


async def _fetch() -> tuple[Prices | None, float | None]:
    """Prix de nos modèles et taux de change ; None pour ce qui n'a pas pu être lu."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, transport=TRANSPORT) as client:
        pages = await asyncio.gather(_get(client, PRICES_URL), _get(client, RATE_URL), return_exceptions=True)
    prices = rate = None
    try:
        if isinstance(pages[0], str):
            ours = {m.id for m in MODELS}
            prices = {k: v for k, v in parse_prices(pages[0]).items() if k in ours} or None
        if isinstance(pages[1], str):
            rate = parse_rate(pages[1])
    except PricesUnavailable as exc:
        log.warning("%s", exc)
    for url, page in zip((PRICES_URL, RATE_URL), pages, strict=True):
        if isinstance(page, BaseException):
            log.warning("%s injoignable : %s", url, type(page).__name__)
    if isinstance(pages[0], str) and prices is None:
        log.warning("Prix introuvables dans %s : la page a changé de forme", PRICES_URL)
    return prices, rate


# --- Mise à jour ----------------------------------------------------------------------------------


async def refresh(session: AsyncSession, user_id: uuid.UUID | None = None) -> AiPrices:
    """Relève les prix maintenant et les enregistre. Lève PricesUnavailable si OpenAI n'a pas pu être lu."""
    prices, rate = await _fetch()
    row = await session.get(PlatformSetting, KEY, with_for_update=True, populate_existing=True)
    if row is None:
        row = PlatformSetting(key=KEY, value={})
        session.add(row)
    now = datetime.now(UTC)
    before = _from(row.value)
    value = {**row.value, "attempted_at": now.isoformat(), "failed": prices is None or rate is None}
    if rate is not None:
        value["usd_per_eur"] = rate
    if prices is not None:
        old = {m.id: (m.input_usd, m.output_usd) for m in before.models}
        changed = {k: {"at": now.isoformat(), "before": list(old[k])} for k, v in prices.items() if v != old[k]}
        value |= {
            "prices": {k: list(v) for k, v in (old | prices).items()},
            "missing": sorted(old.keys() - prices.keys()),
            "changes": (value.get("changes") or {}) | changed,
            "checked_at": now.isoformat(),
        }
        if changed:
            log.info("Prix OpenAI modifiés : %s", ", ".join(sorted(changed)))
            audit.record(session, "admin.ai_prices_updated", user_id=user_id, entity_type="platform_setting",
                         entity_id=KEY,
                         data={k: [c["before"], list(prices[k])] for k, c in changed.items()})
    row.value = value
    await session.commit()
    if prices is None:
        raise PricesUnavailable(
            "Les tarifs d'OpenAI n'ont pas pu être lus : les derniers prix connus restent affichés."
        )
    return _from(value)


def is_due(value: dict, now: datetime) -> bool:
    """Une fois par mois, dès le 1er ; après un échec, chaque jour jusqu'à la réussite."""
    attempted = value.get("attempted_at")
    if attempted and now - datetime.fromisoformat(attempted) < RETRY_AFTER:
        return False
    checked = value.get("checked_at")
    if not checked or value.get("failed"):
        return True
    last = datetime.fromisoformat(checked)
    return (last.year, last.month) != (now.year, now.month)


async def refresh_if_due(sessionmaker: async_sessionmaker[AsyncSession]) -> bool:
    """Vrai si une vérification a été faite. Plusieurs processus : un seul s'en charge."""
    now = datetime.now(UTC)
    async with sessionmaker() as session:
        row = await session.scalar(
            select(PlatformSetting).where(PlatformSetting.key == KEY).with_for_update(skip_locked=True)
        )
        if row is None:
            row = PlatformSetting(key=KEY, value={})
            session.add(row)  # déjà prise par un autre processus : refusé à l'enregistrement
        elif not is_due(row.value, now):
            return False
        row.value = {**row.value, "attempted_at": now.isoformat()}
        try:
            await session.commit()
        except IntegrityError:
            return False
    async with sessionmaker() as session:
        try:
            await refresh(session)
        except PricesUnavailable as exc:
            log.warning("%s", exc)
    return True


async def keep_current(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Tâche de fond : regarde chaque heure si la vérification du mois est à faire."""
    while True:
        try:
            await refresh_if_due(sessionmaker)
        except Exception:  # noqa: BLE001 - base redémarrée ou injoignable : nouvel essai dans une heure
            log.exception("Vérification des prix OpenAI impossible")
        await asyncio.sleep(LOOK_EVERY)
