import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Configuration lue depuis les variables d'environnement ou le fichier .env."""

    # Le .env du dossier backend est lu quel que soit le dossier de lancement.
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SAH-IA SAV Remboursement"
    environment: str = "development"
    api_prefix: str = "/api/v1"

    database_url: str = "postgresql+asyncpg://postgres:CHANGE_ME@localhost:5432/sav_base"
    sql_echo: bool = False
    # Connexions gardées ouvertes par processus, et connexions de plus lors d'un pic.
    db_pool_size: int = 10
    db_max_overflow: int = 10
    # Une requête plus longue est arrêtée : elle ne bloque pas les autres utilisateurs (secondes).
    db_statement_timeout: int = 30

    secret_key: str = Field(min_length=32)
    access_token_expire_minutes: int = 60 * 8
    jwt_algorithm: str = "HS256"

    # Chiffrement des clés API des boutiques (clé Fernet, distincte de secret_key).
    encryption_key: str = ""
    # Délai maximal d'un appel vers une boutique (secondes).
    shop_timeout_seconds: float = 20.0
    # Autoriser une boutique sur une adresse interne (localhost, 192.168…). Vide = en développement seulement.
    allow_private_shops: bool | None = None

    # Fichiers déposés et images des pages (hors dépôt git).
    storage_dir: Path = BACKEND_DIR / "storage"
    max_upload_mb: int = 50
    max_pages: int = 300

    # Lecture des pages par OpenAI (modèle avec vision et sorties JSON strictes).
    openai_api_key: str = ""
    openai_model: str = "gpt-6.1-terra"
    # Pour les modèles à raisonnement : none, low, medium, high (vide = valeur du modèle).
    openai_reasoning_effort: str = ""
    extraction_concurrency: int = 3
    render_dpi: int = 200
    # « inline » : lecture dans le serveur web, un seul processus (développement).
    # « external » : lecture par « python -m app.worker », autant de processus que nécessaire (production).
    worker_mode: Literal["inline", "external"] = "inline"
    # Bons lus en même temps par un processus de lecture.
    worker_imports: int = 4

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    # Adresse de l'interface (liens des e-mails et retours de paiement).
    frontend_url: str = "http://localhost:5173"

    # Inscription en libre-service et crédits d'essai (1 crédit = 1 page lue par l'IA).
    allow_signup: bool = True
    trial_credits: int = 50
    # En développement, les nouvelles organisations reçoivent beaucoup plus de crédits.
    dev_trial_credits: int = 10_000

    # Paiement : « stripe », « simulated » (développement, aucun vrai paiement) ou vide = automatique
    # (Stripe si une clé est renseignée, sinon simulation en développement, sinon désactivé).
    billing_provider: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_starter: str = ""
    stripe_price_pro: str = ""
    stripe_price_pack: str = ""
    stripe_api_base: str = "https://api.stripe.com"

    # Shopify : version de l'API Admin GraphQL.
    shopify_api_version: str = "2026-10"

    # Envoi des e-mails (confirmation d'adresse). Sans serveur SMTP, le lien est écrit
    # dans le journal du serveur (et affiché à l'écran en développement).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str) and not value.startswith("["):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    @model_validator(mode="after")
    def _refuse_weak_secrets(self) -> "Settings":
        if self.is_dev:
            return self
        weak = [name for name, value in (("SECRET_KEY", self.secret_key), ("DATABASE_URL", self.database_url))
                if re.search(r"change[-_]?me|remplacer|mot_de_passe", value, re.IGNORECASE)]
        if weak or not self.encryption_key:
            names = ", ".join([*weak, *([] if self.encryption_key else ["ENCRYPTION_KEY"])])
            raise ValueError(f"Valeur absente ou d'exemple, refusée en production : {names}")
        return self

    @property
    def is_dev(self) -> bool:
        return self.environment == "development"

    @property
    def private_shops_allowed(self) -> bool:
        return self.is_dev if self.allow_private_shops is None else self.allow_private_shops

    @property
    def payment_provider(self) -> str | None:
        """Prestataire de paiement effectif, ou None si le paiement est désactivé."""
        choice = self.billing_provider.strip().lower()
        if choice == "simulated":
            return "simulated" if self.is_dev else None  # jamais de faux paiement en production
        if choice == "stripe" or (not choice and self.stripe_secret_key):
            return "stripe" if self.stripe_secret_key else None
        return "simulated" if self.is_dev else None


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
