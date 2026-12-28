"""Format exact de ce que l'IA renvoie pour une page (sortie JSON stricte)."""

from typing import Literal

from pydantic import BaseModel, Field

Location = Literal["header", "order_table", "body_text", "footer", "address", "line_item", "other"]
KindGuess = Literal[
    "marketplace_order_number",
    "shop_order_reference",
    "shop_order_id",
    "customer_number",
    "delivery_number",
    "invoice_number",
    "tracking_number",
    "phone",
    "company_or_bank",
    "other",
]
MarkValue = Literal["R", "G", "OK", "NONE", "OTHER"]


class Identifier(BaseModel):
    value: str = Field(description="Valeur exacte telle qu'imprimée, sans espaces superflus")
    label: str = Field(description="Libellé imprimé à côté ou en en-tête de colonne, vide si aucun")
    location: Location
    kind_guess: KindGuess
    confidence: float = Field(ge=0, le=1)


class Line(BaseModel):
    row_index: int
    article_ref: str | None
    description: str
    ean: str | None = Field(description="Code EAN/GTIN de 8 à 14 chiffres, chiffres seuls (recoller s'il est coupé)")
    size: str | None
    quantity: int | None
    quantity_text: str = Field(description="Quantité exactement comme imprimée/écrite, ex. « 1 », « 2* »")
    returned_quantity_text: str | None = Field(description="Fraction manuscrite comme « 1/2 », sinon null")
    mark: MarkValue
    mark_text: str = Field(description="Ce qui est écrit à la main pour cette ligne, vide si rien")
    mark_confidence: float = Field(ge=0, le=1)


class PageExtraction(BaseModel):
    document_type: str
    language: str
    marketplace: str | None
    is_continuation: bool = Field(description="Vrai si la page prolonge le tableau de la page précédente sans nouvel en-tête de commande")
    identifiers: list[Identifier]
    order_date: str | None = Field(description="Date de commande au format AAAA-MM-JJ")
    total_amount: float | None
    currency: str | None = Field(description="Code ISO 4217, ex. EUR, PLN, DKK")
    lines: list[Line]
    handwritten_notes: list[str]
    has_handwriting: bool
    reading_issues: str | None


def _strict(schema: dict) -> dict:
    """Adapte le schéma pydantic aux sorties strictes d'OpenAI : tout requis, rien d'autre."""
    if isinstance(schema, dict):
        schema.pop("title", None)
        schema.pop("default", None)
        # Bornes numériques non prises en charge partout : la validation pydantic les vérifie.
        for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
            schema.pop(key, None)
        if schema.get("type") == "object" and "properties" in schema:
            schema["required"] = list(schema["properties"].keys())
            schema["additionalProperties"] = False
        for value in schema.values():
            if isinstance(value, dict):
                _strict(value)
            elif isinstance(value, list):
                for item in value:
                    _strict(item)
    return schema


def openai_json_schema() -> dict:
    return _strict(PageExtraction.model_json_schema())
