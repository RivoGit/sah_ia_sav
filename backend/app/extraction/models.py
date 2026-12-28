"""Modèles OpenAI proposés pour lire les bons, avec leur tarif public.

Prix de départ, relevés sur https://developers.openai.com/api/docs/pricing : ``app.services.ai_prices``
les remplace chaque mois. Ils servent à l'affichage : rien n'est facturé à partir d'eux.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ImportPage

PRICES_DATE = date(2026, 12, 28)
USD_PER_EUR = 1.07  # taux de référence de la BCE, 18 décembre 2026

# Page type (consigne, page entière et zoom) : sert d'estimation tant qu'un modèle a lu peu de pages.
# Moyenne de 67 bons réels lus avec gpt-6.1-terra, réflexion « low », le 28 décembre 2026.
TYPICAL_INPUT = 7100
TYPICAL_OUTPUT = 650
MIN_PAGES = 20


@dataclass(frozen=True)
class AiModel:
    id: str
    input_usd: float  # par million de jetons
    output_usd: float
    can_skip_reasoning: bool = True  # accepte l'effort « none »
    recommended: bool = False


MODELS = (
    AiModel("gpt-6-luna", 0.10, 0.50),
    AiModel("gpt-6.1-terra", 1.00, 5.00, recommended=True),
    AiModel("gpt-6.2-sol", 2.00, 10.00, can_skip_reasoning=False),
    AiModel("gpt-6.3-astra", 8.00, 40.00, can_skip_reasoning=False),
)

# Arrêtés par OpenAI le 11 décembre 2026.
RETIRED = ("gpt-5", "gpt-5-mini", "gpt-5-nano", "gpt-5-pro")


def find(model: str) -> AiModel | None:
    return next((m for m in MODELS if m.id == model), None)


def is_retired(model: str) -> bool:
    return any(model == name or model.startswith(f"{name}-2025-") for name in RETIRED)


async def cost_per_page(session: AsyncSession, model: AiModel, usd_per_eur: float = USD_PER_EUR) -> tuple[float, int]:
    """Coût d'une page en euros, et nombre de pages mesurées (0 : estimation)."""
    pages, tokens_in, tokens_out = (await session.execute(
        select(func.count(), func.avg(ImportPage.input_tokens), func.avg(ImportPage.output_tokens)).where(
            # OpenAI renvoie parfois le nom daté du modèle (« …-2026-12-01 »).
            or_(ImportPage.model == model.id, ImportPage.model.startswith(f"{model.id}-20", autoescape=True)),
            ImportPage.input_tokens.is_not(None), ImportPage.output_tokens.is_not(None),
        )
    )).one()
    if pages < MIN_PAGES:
        pages, tokens_in, tokens_out = 0, TYPICAL_INPUT, TYPICAL_OUTPUT
    usd = (float(tokens_in) * model.input_usd + float(tokens_out) * model.output_usd) / 1_000_000
    return round(usd / usd_per_eur, 5), pages
