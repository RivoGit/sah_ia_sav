"""Formules et recharge (prix HT, 1 crédit = 1 page lue par l'IA).

Ces valeurs sont celles d'origine : le super-administrateur peut les modifier
depuis la plateforme (voir ``app.services.platform``).
"""

from dataclasses import dataclass

from app.core.i18n import current_lang
from app.models.billing import PlanCode


@dataclass(frozen=True)
class Plan:
    code: PlanCode
    name: str
    price_eur: int | None  # par mois ; None = sur devis
    pages_per_month: int | None  # None = sur mesure (Business)
    max_shops: int | None  # None = illimité
    max_users: int | None
    self_serve: bool  # peut être souscrit depuis l'application
    description: str
    name_en: str = ""  # vide = nom français (traduit s'il est connu)
    description_en: str = ""
    visible: bool = True  # proposée sur la page d'accueil et dans « Abonnement »
    featured: bool = False  # mise en avant (« Recommandé »)
    signup_pages: int = 0  # pages offertes à l'inscription (essai uniquement)
    stripe_price: str = ""
    # Anciens tarifs Stripe : les abonnés en cours restent rattachés à leur formule.
    old_stripe_prices: tuple[str, ...] = ()

    @property
    def max_organisations(self) -> int | None:
        """Organisations à créer en plus de la première : aucune en essai, sinon autant que d'utilisateurs."""
        return 0 if self.code == PlanCode.trial else self.max_users

    @property
    def label(self) -> str:
        return self.name_en if self.name_en and current_lang.get() == "en" else self.name

    @property
    def text(self) -> str:
        return self.description_en if self.description_en and current_lang.get() == "en" else self.description


PLANS: dict[PlanCode, Plan] = {
    PlanCode.trial: Plan(
        PlanCode.trial, "Essai", 0, None, 1, 2, False,
        "Crédits offerts à l'inscription pour découvrir l'application.",
        name_en="Trial", description_en="Free credits on sign-up to try the app.",
    ),
    PlanCode.starter: Plan(
        PlanCode.starter, "Starter", 39, 500, 2, 3, True,
        "Pour une boutique qui traite quelques centaines de bons par mois.",
        name_en="Starter", description_en="For a shop that handles a few hundred slips a month.",
    ),
    PlanCode.pro: Plan(
        PlanCode.pro, "Pro", 99, 1500, 5, 10, True,
        "Pour les équipes SAV avec plusieurs boutiques.",
        name_en="Pro", description_en="For customer service teams with several shops.", featured=True,
    ),
    PlanCode.business: Plan(
        PlanCode.business, "Business", None, None, None, None, False,
        "Volumes et limites sur mesure, sur devis.",
        name_en="Business", description_en="Custom volumes and limits, on quote.",
    ),
}


@dataclass(frozen=True)
class Pack:
    pages: int
    price_eur: int
    validity_days: int
    stripe_price: str = ""


PACK = Pack(pages=500, price_eur=35, validity_days=365)
