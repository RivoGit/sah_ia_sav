"""Lecture d'une page par un modèle de vision.

L'IA ne décide rien : elle recopie ce qu'elle voit (numéros, lignes, marques
manuscrites). Le classement des numéros, la recherche dans la boutique et la
décision total / partiel sont faits ensuite par des règles fixes.
"""

import base64
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Protocol

from fastapi import Depends
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.extraction.schema import PageExtraction, openai_json_schema
from app.services import platform

SYSTEM_PROMPT = """Tu lis des bons de livraison ou de retour scannés (e-commerce, souvent des marketplaces comme Zalando), dans n'importe quelle langue et n'importe quelle mise en page (allemand, français, italien, espagnol, néerlandais, polonais, suédois, danois, norvégien, finnois, tchèque, portugais, roumain, grec… et toute autre). Une même page peut mêler plusieurs langues. Comprends chaque libellé dans sa langue ; recopie les textes tels qu'imprimés, sans les traduire. Tu n'inventes jamais une valeur absente ou illisible. language : code ISO 639-1 de la langue principale (de, it, fr…).

1. IDENTIFIANTS — Relève TOUS les numéros et codes qui peuvent identifier la commande, le client, la livraison ou la facture, où qu'ils soient : en-tête, tableau de commande, texte, pied de page. Les libellés sont peu fiables et changent d'un bon à l'autre (ex. « Kunden-Nr », « Bestell-Nr », « Numero cliente », « Riferimento ordine », « Numero d'ordine », « Número de pedido », « Nr zamówienia », « Ordernummer », « - », aucun libellé) : recopie le libellé tel quel, puis donne ton hypothèse de type dans kind_guess d'après le libellé ET la forme du numéro :
   - marketplace_order_number : numéro de commande de la marketplace (chez Zalando, souvent 14 chiffres) ;
   - shop_order_reference : référence de commande de la boutique (chez PrestaShop, souvent 9 lettres majuscules) ;
   - shop_order_id : identifiant numérique interne de commande (souvent 6 à 8 chiffres, mais parfois 1 à 4 chiffres dans une boutique récente, ex. « 6 »). Il est souvent dans la première colonne du tableau de commande, même sous un libellé « numéro client » (« Kunden-Nr », « Numero cliente », « N° client »…) : dans ce cas, choisis shop_order_id ;
   - customer_number, delivery_number (ex. « LI1234567 »), invoice_number, tracking_number ;
   - phone, company_or_bank (RCS, TVA, IBAN, BIC) : à relever aussi, avec ce type.
   Regarde aussi le bloc en haut à droite, sous le titre du document (« LIEFERSCHEIN », « LIVRAISON »…) : il contient souvent une date et un code imprimé en gris clair (référence de commande ou numéro de livraison), à relever même sans libellé, avec location = "header".
   N'écarte jamais un numéro du tableau de commande parce qu'il est court. N'inclus pas les codes EAN des articles ni les dates. Un même numéro répété avec des libellés différents : une entrée par libellé.

2. LIGNES — Pour CHAQUE ligne de CHAQUE tableau d'articles, dans l'ordre, une entrée dans lines, même si elle n'a aucune annotation. ean : tout code de 8 à 14 chiffres de la ligne, quelle que soit sa colonne ou son libellé (EAN, GTIN, « Händler Art.-Nr. », « - », code fournisseur…) ; il est presque toujours coupé sur deux lignes dans sa cellule : recolle les morceaux (ex. « 366291543 » + « 3419 » → « 3662915433419 »). Un EAN fait 13 chiffres (parfois 8, 12 ou 14) : si tu n'en as que 9 ou 10, c'est qu'il te manque la deuxième ligne de la cellule, relis-la. Ne le confonds pas avec l'emplacement de stock (ex. « NOU 8 C 4 »). quantity_text : la quantité exactement comme imprimée (ex. « 1 », « 2* »).

3. MARQUES MANUSCRITES — Regarde la marge droite, la colonne quantité et autour de chaque ligne. Rattache chaque marque à la ligne la plus proche (une flèche ou un trait relie souvent la marque à la quantité).
   - R → mark = "R" (article retourné). Il prend des formes variées : cursif, très penché, au bout d'une flèche ou d'un trait venant de la quantité (« —R », « ⁄R »), précédé d'un petit trait vertical qui n'est PAS un chiffre (« |R », « IR », « 1R » se lisent R), entouré d'un cercle ou avec une grande boucle, parfois doublé. Un R entouré reste un R.
   - G → "G" (article gardé) : ressemble à un « 6 » ou à un « C » avec une petite barre horizontale vers l'intérieur, sans jambe oblique en bas à droite ; souvent accompagné de « ok » en dessous (« G ok » → "G").
   - « ok » seul, coche → "OK" (gardé) ; rien → "NONE" ; marque vraiment illisible → "OTHER".
   Pour trancher entre R et G : le R a une jambe oblique qui part vers le bas à droite ; le G n'en a pas. Si tu hésites, garde ta meilleure lecture et baisse mark_confidence.
   QUANTITÉ « 2* » (souvent entourée de rouge) : cherche la fraction manuscrite à côté (« 1/2 », « 2/2 », « retour - 1 », « retour les 2 ») et recopie-la dans returned_quantity_text sous la forme « retournés/commandés » (ex. « 1/2 ») ; mark = "R" si au moins un article est retourné.
   MOTS MANUSCRITS, en toute langue : retourné (« retour », « return », « Rückgabe », « reso », « devolución », « zwrot »…) → "R" ; gardé (« gardé », « kept », « behalten », « tenuto »…) → "G".
   Recopie ce qui est écrit dans mark_text. mark_confidence : ta certitude sur la marque (baisse-la si un trait ou une tache peut être confondu avec une lettre). Les taches et traits de scanner ne sont pas des marques.

La deuxième image, si elle est fournie, est un agrandissement de la moitié droite de la même page : sers-t'en pour lire les EAN et les marques manuscrites avec précision, mais ne compte pas deux fois les lignes.

4. AUTRES — has_handwriting : vrai s'il y a la moindre écriture manuscrite. handwritten_notes : les annotations manuscrites non rattachées à une ligne. is_continuation : vrai si la page ne fait que prolonger le tableau de la page précédente (pas d'en-tête de commande). order_date : la date de COMMANDE (« Bestelldatum », « Data dell'ordine », « Order date »…), pas celle du document. total_amount : le montant total payé de la commande, avec un point décimal (« 1.299,50 € » → 1299.50) ; currency : code ISO. reading_issues : ce qui t'a gêné (zone illisible, page tronquée…), sinon null."""


class ExtractionError(Exception):
    """Erreur présentable à l'utilisateur."""


@dataclass
class ExtractionResult:
    data: PageExtraction
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class PageExtractor(Protocol):
    async def extract(
        self, image: bytes, mime: str = "image/jpeg", zoom: bytes | None = None
    ) -> ExtractionResult: ...


class OpenAIExtractor:
    def __init__(self, api_key: str, model: str, reasoning_effort: str = "", client=None) -> None:
        if client is None:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=api_key, max_retries=5, timeout=180)
        self._client = client
        self.model = model
        self.reasoning_effort = reasoning_effort

    async def extract(
        self, image: bytes, mime: str = "image/jpeg", zoom: bytes | None = None
    ) -> ExtractionResult:
        import openai

        def part(data: bytes) -> dict:
            uri = f"data:{mime};base64,{base64.b64encode(data).decode()}"
            return {"type": "image_url", "image_url": {"url": uri, "detail": "high"}}

        content = [{"type": "text", "text": "Lis cette page et renvoie le JSON demandé."}, part(image)]
        if zoom:
            content.append(part(zoom))
        params: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "page_extraction", "strict": True, "schema": openai_json_schema()},
            },
        }
        if self.reasoning_effort:
            params["reasoning_effort"] = self.reasoning_effort

        try:
            response = await self._client.chat.completions.create(**params)
        except openai.AuthenticationError:
            raise ExtractionError("Clé OpenAI refusée : vérifiez OPENAI_API_KEY.") from None
        except openai.PermissionDeniedError:
            raise ExtractionError(f"Le modèle « {self.model} » n'est pas accessible avec cette clé.") from None
        except openai.NotFoundError:
            raise ExtractionError(f"Modèle OpenAI inconnu : « {self.model} ».") from None
        except openai.RateLimitError as exc:
            if getattr(exc, "code", None) == "insufficient_quota":
                raise ExtractionError(
                    "Crédit OpenAI épuisé : rechargez le compte (Billing) puis relancez l'import."
                ) from None
            raise ExtractionError("Limite de débit OpenAI atteinte : relancez l'import dans quelques minutes.") from None
        except openai.BadRequestError as exc:
            raise ExtractionError(f"Requête refusée par OpenAI : {exc.message}") from None
        except (openai.APIConnectionError, openai.APITimeoutError):
            raise ExtractionError("OpenAI injoignable (réseau ou délai dépassé).") from None
        except openai.APIStatusError as exc:
            raise ExtractionError(f"Erreur OpenAI {exc.status_code}.") from None

        choice = response.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ExtractionError(f"Lecture refusée par le modèle : {choice.message.refusal}")
        if choice.finish_reason == "length":
            raise ExtractionError("Réponse du modèle tronquée (page trop chargée).")
        try:
            data = PageExtraction.model_validate(json.loads(choice.message.content or ""))
        except (ValueError, ValidationError) as exc:
            raise ExtractionError(f"Réponse du modèle invalide : {str(exc)[:200]}") from None

        usage = response.usage
        return ExtractionResult(
            data=data,
            model=response.model or self.model,
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )


class MissingKeyExtractor:
    async def extract(
        self, image: bytes, mime: str = "image/jpeg", zoom: bytes | None = None
    ) -> ExtractionResult:
        raise ExtractionError("Clé OpenAI manquante : renseignez OPENAI_API_KEY dans backend/.env.")


def build_extractor(model: str, reasoning_effort: str) -> PageExtractor:
    settings = get_settings()
    if not settings.openai_api_key:
        return MissingKeyExtractor()
    return _openai(settings.openai_api_key, model, reasoning_effort)


@lru_cache(maxsize=8)
def _openai(api_key: str, model: str, reasoning_effort: str) -> PageExtractor:
    """Un seul client par réglage : ses connexions servent à toutes les lectures."""
    return OpenAIExtractor(api_key, model, reasoning_effort)


async def get_extractor(session: Annotated[AsyncSession, Depends(get_session)]) -> PageExtractor:
    """Dépendance FastAPI (remplacée dans les tests par un faux lecteur)."""
    general = (await platform.load(session)).general
    return build_extractor(general.openai_model, general.openai_reasoning_effort)
