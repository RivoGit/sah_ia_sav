"""Traduction anglaise des messages du serveur.

Le code produit ses messages en français. Quand le client demande l'anglais
(en-tête ``Accept-Language: en``), le middleware traduit à la volée les champs
texte des réponses JSON : erreurs, explications des décisions, messages des
boutiques… Les données saisies par les utilisateurs ne sont pas touchées : seuls
les textes présents dans ``CATALOG`` (exacts, ou modèles avec ``{variables}``)
sont remplacés. Les variables capturées sont elles-mêmes traduites si possible
(ex. « Échec : {message} »).
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

Lang = str  # "fr" | "en"

current_lang: ContextVar[Lang] = ContextVar("current_lang", default="fr")


def parse_accept_language(header: str | None) -> Lang:
    """Première langue demandée : anglais si elle commence par « en », sinon français."""
    if not header:
        return "fr"
    first = header.split(",")[0].split(";")[0].strip().lower()
    return "en" if first.startswith("en") else "fr"


# Texte français → anglais. Les {noms} sont des variables (gardées, ou traduites si connues).
CATALOG: dict[str, str] = {
    # Accès et comptes
    "Session invalide ou expirée": "Invalid or expired session",
    "Droits insuffisants": "Insufficient permissions",
    "Réservé à l'administrateur de la plateforme": "Reserved for the platform administrator",
    "Confirmez d'abord votre adresse e-mail (lien reçu à l'inscription).":
        "Please confirm your email address first (link sent when you signed up).",
    "E-mail ou mot de passe incorrect": "Incorrect email or password",
    "Aucune organisation active pour ce compte": "No active organization for this account",
    "Organisation non accessible": "Organization not accessible",
    "Mot de passe actuel incorrect": "Current password is incorrect",
    "Les inscriptions sont fermées": "Sign-ups are closed",
    "Trop d'inscriptions : réessayez plus tard": "Too many sign-ups: please try again later",
    "Un compte existe déjà avec cette adresse : connectez-vous.":
        "An account already exists with this address: please sign in.",
    "Lien invalide ou expiré : demandez-en un nouveau.": "Invalid or expired link: request a new one.",
    "Trop d'essais : réessayez dans quelques minutes": "Too many attempts: please try again in a few minutes",
    "Serveur très sollicité : réessayez dans un instant": "The server is very busy: please try again in a moment",
    "Modifié au même moment par quelqu'un d'autre : réessayez": "Changed by someone else at the same time: please try again",
    "Erreur du serveur, réessayez plus tard.": "Server error, please try again later.",
    "Requête trop volumineuse": "Request too large",
    "Lecture interrompue plusieurs fois : relancez l'import.": "Reading was interrupted several times: run the import again.",
    "Organisation introuvable": "Organization not found",
    "Vous ne pouvez pas bloquer votre propre organisation": "You cannot block your own organization",
    "Il faut au moins un propriétaire": "There must be at least one owner",
    "Utilisateur introuvable": "User not found",
    "Seul l'administrateur de la plateforme SAH-IA peut attribuer le rôle Administrateur ou Propriétaire.":
        "Only the SAH-IA platform administrator can assign the Administrator or Owner role.",
    "Rôle supérieur au vôtre": "Role higher than yours",
    "Cet utilisateur est déjà membre": "This user is already a member",
    "Cet utilisateur est déjà membre de « {name} »": "This user is already a member of “{name}”",
    "Organisation « {name} » : {message}": "Organization “{name}”: {message}",
    "Indiquez le nom de l'organisation": "Enter the organization's name",
    "Vous ne pouvez pas vous désactiver": "You cannot disable yourself",
    "Vous êtes le seul administrateur de la plateforme : votre compte ne peut pas être supprimé, "
    "sinon plus personne ne pourrait la gérer.":
        "You are the only platform administrator: your account cannot be deleted, "
        "otherwise nobody could manage it.",
    "Vous êtes le seul propriétaire de « {name} », utilisée par d'autres personnes : demandez à l'équipe "
    "SAH-IA de nommer un autre propriétaire avant de supprimer votre compte.":
        "You are the only owner of “{name}”, which other people use: ask the SAH-IA team to name another owner "
        "before deleting your account.",
    "Un bon de « {name} » est en cours de traitement : attendez la fin avant de supprimer votre compte.":
        "A slip from “{name}” is being processed: wait until it finishes before deleting your account.",
    "{message} Votre compte n'a pas été supprimé.": "{message} Your account was not deleted.",
    "Boutique inconnue dans la liste d'accès": "Unknown shop in the access list",
    # Abonnement et crédits
    "Simulation indisponible": "Simulation unavailable",
    "Paiement introuvable": "Payment not found",
    "Formule {plan} activée.": "{plan} plan activated.",
    "Changement demandé : il sera actif dès la confirmation de Stripe.":
        "Change requested: it will take effect as soon as Stripe confirms.",
    "Redirection vers la page de paiement…": "Redirecting to the payment page…",
    "Essai": "Trial",
    "Crédits offerts à l'inscription pour découvrir l'application.": "Free credits on sign-up to try the app.",
    "Pour une boutique qui traite quelques centaines de bons par mois.":
        "For a shop that handles a few hundred slips a month.",
    "Pour les équipes SAV avec plusieurs boutiques.": "For customer service teams with several shops.",
    "Volumes et limites sur mesure, sur devis.": "Custom volumes and limits, on quote.",
    "Tarif Stripe non configuré pour cet achat (Plateforme → Abonnements).":
        "Stripe price not configured for this purchase (Platform → Subscriptions).",
    "Renseignez l'identifiant du tarif Stripe (price_…) pour vendre en ligne.":
        "Enter the Stripe price ID (price_…) to sell online.",
    "Ce tarif Stripe est archivé : choisissez un tarif actif.": "This Stripe price is archived: choose an active one.",
    "Ce tarif Stripe doit être mensuel.": "This Stripe price must be monthly.",
    "Ce tarif Stripe doit être un paiement unique.": "This Stripe price must be a one-off payment.",
    "Le prix saisi ({n} €) ne correspond pas au tarif Stripe : créez un tarif de ce montant dans Stripe et collez son identifiant.":
        "The price entered (€{n}) does not match the Stripe price: create a price for this amount in Stripe and paste its ID.",
    "Une formule vendue en ligne a besoin d'un prix et d'un nombre de crédits par mois.":
        "A plan sold online needs a price and a number of credits per month.",
    "Des clients payants utilisent cette formule : indiquez un nombre de crédits par mois.":
        "Paying customers are on this plan: enter a number of credits per month.",
    "Les tarifs d'OpenAI n'ont pas pu être lus : les derniers prix connus restent affichés.":
        "OpenAI's prices could not be read: the last known prices remain displayed.",
    "OpenAI a arrêté le modèle {model} : choisissez-en un autre.":
        "OpenAI has shut down the {model} model: please choose another one.",
    "Le modèle {model} a besoin d'une réflexion : choisissez « Faible » ou plus.":
        "The {model} model needs reasoning: choose “Low” or higher.",
    "Le paiement en ligne n'est pas encore configuré : contactez-nous.":
        "Online payment is not configured yet: please contact us.",
    "Cette formule n'est pas disponible en ligne : contactez-nous.":
        "This plan is not available online: please contact us.",
    "C'est déjà votre formule.": "This is already your plan.",
    "Abonnement Stripe sans article : contactez-nous.": "Stripe subscription without items: please contact us.",
    "Aucun compte de paiement Stripe pour cette organisation.": "No Stripe payment account for this organization.",
    "Aucun abonnement en cours.": "No active subscription.",
    "Ce paiement a déjà été traité.": "This payment has already been processed.",
    "Aucun abonnement simulé en cours.": "No active simulated subscription.",
    "Formule {plan} : crédits du mois": "{plan} plan: monthly credits",
    "Formule {plan} : pages du mois": "{plan} plan: monthly credits",  # anciennes attributions
    "Passage à la formule {plan} : crédits supplémentaires du mois": "Upgrade to the {plan} plan: extra monthly credits",
    "Passage à la formule {plan} : pages supplémentaires du mois": "Upgrade to the {plan} plan: extra monthly credits",
    "formule {plan} : crédits du mois attribués": "{plan} plan: monthly credits granted",
    "Stripe n'est pas configuré (STRIPE_SECRET_KEY).": "Stripe is not configured (STRIPE_SECRET_KEY).",
    "Stripe est injoignable : réessayez dans un instant.": "Stripe is unreachable: please try again shortly.",
    "Réponse inattendue de Stripe ({status}).": "Unexpected response from Stripe ({status}).",
    "Stripe : {message}": "Stripe: {message}",
    "erreur {status}": "error {status}",
    "Secret de webhook Stripe manquant (STRIPE_WEBHOOK_SECRET).": "Missing Stripe webhook secret (STRIPE_WEBHOOK_SECRET).",
    "Signature Stripe invalide.": "Invalid Stripe signature.",
    "Signature Stripe expirée.": "Expired Stripe signature.",
    "Événement Stripe illisible.": "Unreadable Stripe event.",
    "Recharge de {n} crédits": "Top-up of {n} credits",
    "Recharge de {n} pages": "Top-up of {n} credits",
    "Crédits offerts par SAH-IA": "Credits offered by SAH-IA",
    "Crédits d'essai offerts à l'inscription": "Trial credits offered on sign-up",
    "Crédits rendus": "Credits refunded",
    "Crédits épuisés : rechargez votre compte (Abonnement) puis relancez l'import.":
        "Out of credits: top up your account (Subscription) then retry the import.",
    "Crédits insuffisants : il faut {needed} crédit(s) (1 par page) et il en reste {available}. "
    "Rechargez votre compte dans « Abonnement ».":
        "Not enough credits: {needed} credit(s) needed (1 per page) and {available} left. "
        "Top up your account under “Subscription”.",
    "Votre formule {plan} permet {maximum} boutique(s). Passez à une formule supérieure dans « Abonnement ».":
        "Your {plan} plan allows {maximum} shop(s). Upgrade your plan under “Subscription”.",
    "Votre formule {plan} permet {maximum} utilisateur(s) actif(s). "
    "Passez à une formule supérieure dans « Abonnement ».":
        "Your {plan} plan allows {maximum} active user(s). Upgrade your plan under “Subscription”.",
    "Votre formule {plan} permet {maximum} organisation(s) supplémentaire(s). "
    "Passez à une formule supérieure dans « Abonnement ».":
        "Your {plan} plan allows {maximum} additional organization(s). Upgrade your plan under “Subscription”.",
    "Créer d'autres organisations est possible à partir de la formule {plan}. "
    "Passez à une formule supérieure dans « Abonnement ».":
        "You can create more organizations from the {plan} plan upwards. Upgrade your plan under “Subscription”.",
    "L'abonnement se gère depuis l'organisation « {name} ».":
        "The subscription is managed from the organization “{name}”.",
    "« {name} » porte l'abonnement de « {other} », encore utilisée par d'autres personnes : demandez à l'équipe "
    "SAH-IA de nommer un autre propriétaire avant de supprimer votre compte.":
        "“{name}” holds the subscription of “{other}”, which other people still use: ask the SAH-IA team to appoint "
        "another owner before deleting your account.",
    # Imports
    "Import introuvable": "Import not found",
    "Ligne d'historique introuvable": "History entry not found",
    "L'historique a changé entre-temps : vérifiez puis recommencez":
        "The history changed in the meantime: check it and try again",
    "Boutique introuvable": "Shop not found",
    "Choisissez la boutique concernée": "Choose the shop",
    "Aucun fichier reçu": "No file received",
    "Aucun fichier reçu.": "No file received.",
    "{n} fichiers au maximum par bon": "{n} files at most per slip",
    "Fichiers trop lourds (max. {n} Mo au total)": "Files too large (max. {n} MB in total)",
    "Le document ne contient aucune page": "The document has no pages",
    "Ce fichier a déjà été importé ({file}, {date}). Cochez « importer quand même » pour recommencer.":
        "This file has already been imported ({file}, {date}). Tick “import anyway” to start again.",
    "Traitement en cours : attendez la fin": "Processing in progress: please wait until it finishes",
    "Traitement déjà en cours": "Processing already in progress",
    "Page introuvable": "Page not found",
    "Image introuvable": "Image not found",
    "« {name} » : image trop grande.": "“{name}”: image too large.",
    "« {name} » n'est ni un PDF ni une image lisible ({formats}).": "“{name}” is neither a PDF nor a readable image ({formats}).",
    "« {name} » : PDF illisible ou protégé par mot de passe.": "“{name}”: unreadable or password-protected PDF.",
    "Le bon dépasse {n} pages.": "The slip exceeds {n} pages.",
    "Fichier PDF illisible ou protégé par mot de passe.": "Unreadable or password-protected PDF file.",
    "Traitement interrompu par un redémarrage": "Processing interrupted by a restart",
    "Traitement interrompu par un redémarrage : relancez-le.": "Processing interrupted by a restart: please retry it.",
    "Erreur inattendue pendant la lecture": "Unexpected error while reading",
    "Image de la page introuvable.": "Page image not found.",
    "Page non lue : {error}": "Page not read: {error}",
    "{n} page(s) non lue(s) : {first}": "{n} page(s) not read: {first}",
    "Aucune boutique choisie pour cet import.": "No shop chosen for this import.",
    "Suite de la page {n}.": "Continuation of page {n}.",
    # Lecture par l'IA
    "Clé OpenAI manquante : renseignez OPENAI_API_KEY dans backend/.env.":
        "Missing OpenAI key: set OPENAI_API_KEY in backend/.env.",
    "Lecture refusée par le modèle : {reason}": "Reading refused by the model: {reason}",
    "Réponse du modèle tronquée (page trop chargée).": "Model response truncated (page too dense).",
    "Clé OpenAI refusée : vérifiez OPENAI_API_KEY.": "OpenAI key rejected: check OPENAI_API_KEY.",
    "Le modèle « {model} » n'est pas accessible avec cette clé.": "The model “{model}” is not available with this key.",
    "Modèle OpenAI inconnu : « {model} ».": "Unknown OpenAI model: “{model}”.",
    "Limite de débit OpenAI atteinte : relancez l'import dans quelques minutes.":
        "OpenAI rate limit reached: retry the import in a few minutes.",
    "Requête refusée par OpenAI : {message}": "Request rejected by OpenAI: {message}",
    "OpenAI injoignable (réseau ou délai dépassé).": "OpenAI unreachable (network or timeout).",
    "Réponse du modèle invalide : {message}": "Invalid model response: {message}",
    "Crédit OpenAI épuisé : rechargez le compte (Billing) puis relancez l'import.":
        "OpenAI credit exhausted: top up the account (Billing) then retry the import.",
    # Identification des numéros
    "13 à 16 chiffres : numéro de marketplace": "13 to 16 digits: marketplace number",
    "9 lettres : référence de commande PrestaShop": "9 letters: PrestaShop order reference",
    "10 chiffres commençant par 0 : téléphone": "10 digits starting with 0: phone",
    "« LI » + chiffres : numéro de bon de livraison": "“LI” + digits: delivery note number",
    "5 à 8 chiffres : identifiant de commande probable": "5 to 8 digits: likely order ID",
    "numéro court du tableau de commande : essayé comme ID": "short number in the order table: tried as an ID",
    "l'IA est du même avis": "the AI agrees",
    "Différence avec le bon : total différent.": "Difference with the slip: different total.",
    "Différence avec le bon : référence de commande différente.":
        "Difference with the slip: different order reference.",
    "référence de commande différente": "different order reference",
    "libellé « {label} » cohérent": "label “{label}” consistent",
    # Recherche et recoupement des commandes
    "aucun EAN commun": "no common EAN",
    "Aucun numéro de commande lisible sur la page.": "No readable order number on the page.",
    "Une commande a été trouvée mais ses articles ne correspondent pas au bon.":
        "An order was found but its items do not match the slip.",
    "Aucun numéro du bon ne correspond à une commande de la boutique.":
        "No number on the slip matches an order in the shop.",
    "EAN des articles : {common}/{total} identiques": "Item EANs: {common}/{total} identical",
    "référence d'article identique": "identical item reference",
    "total payé identique ({amount})": "identical total paid ({amount})",
    "Une seule commande trouvée, mais rien sur le bon ne permet de la recouper.":
        "Only one order found, but nothing on the slip allows cross-checking it.",
    "Plusieurs commandes possibles : à choisir lors de la revue.": "Several possible orders: choose one during review.",
    "début d'EAN identique ({n} article(s))": "identical EAN prefix ({n} item(s))",
    "total différent": "different total",
    "Commande confirmée.": "Order confirmed.",
    "Commande confirmée par deux numéros.": "Order confirmed by two numbers.",
    "{n} numéros du bon mènent à cette commande": "{n} numbers on the slip lead to this order",
    # Revue
    "Commande déjà mise à jour dans la boutique : plus modifiable": "Order already updated in the shop: can no longer be changed",
    "Ligne introuvable": "Line not found",
    "Une quantité retournée n'a de sens qu'avec R": "A returned quantity only makes sense with R",
    "Cet import n'est lié à aucune boutique": "This import is not linked to any shop",
    "Page non lue : relancez l'import d'abord": "Page not read: retry the import first",
    "Aucune commande ne correspond à « {value} ».": "No order matches “{value}”.",
    "Plusieurs commandes correspondent : {refs}. Saisissez l'ID de commande.":
        "Several orders match: {refs}. Enter the order ID.",
    "Commande rattachée à la main par {who}.": "Order linked manually by {who}.",
    "Commande rattachée à la main par {who}. Attention : ses articles ne correspondent pas à ceux du bon.":
        "Order linked manually by {who}. Warning: its items do not match those on the slip.",
    "Commande introuvable dans cet import": "Order not found in this import",
    "Validation impossible : {why}": "Cannot approve: {why}",
    "la décision est incertaine : corrigez les marques ou choisissez Total ou Partiel.":
        "the decision is uncertain: correct the marks or choose Full or Partial.",
    "rien à rembourser pour cette commande.": "nothing to refund for this order.",
    "Une application est déjà en cours pour cet import": "An apply is already in progress for this import",
    "Boutique désactivée": "Shop disabled",
    "Aucune commande validée à appliquer": "No approved order to apply",
    # Décisions
    "total": "full",
    "partiel": "partial",
    "aucun remboursement": "no refund",
    "total ou partiel": "full or partial",
    "total ou aucun remboursement": "full or no refund",
    "partiel ou aucun remboursement": "partial or no refund",
    "total ou partiel ou aucun remboursement": "full, partial or no refund",
    "Aucune boutique choisie : la commande n'a pas été cherchée.": "No shop chosen: the order was not looked up.",
    "Commande probable mais non recoupée : à confirmer.": "Probable order but not cross-checked: to confirm.",
    "Plusieurs commandes possibles : à choisir.": "Several possible orders: choose one.",
    "Commande introuvable dans la boutique.": "Order not found in the shop.",
    "Boutique injoignable lors de la recherche.": "Shop unreachable during lookup.",
    "Commande pas encore cherchée.": "Order not looked up yet.",
    "Statut « remboursement total » non choisi dans les réglages de la boutique.":
        "“Full refund” status not chosen in the shop settings.",
    "Statut « remboursement partiel » non choisi dans les réglages de la boutique.":
        "“Partial refund” status not chosen in the shop settings.",
    "{mark} peu sûr ({pct})": "{mark} uncertain ({pct})",
    "aucune marque : gardé": "no mark: kept",
    "aucune marque sur le bon : remboursé": "no mark on the slip: refunded",
    "aucune marque lue, lecture peu sûre ({pct})": "no mark read, uncertain reading ({pct})",
    "quantité retournée incohérente ({returned})": "inconsistent returned quantity ({returned})",
    "quantité retournée non précisée": "returned quantity not specified",
    "écriture manuscrite sur la page, mais aucune marque rattachée": "handwriting on the page, but no mark linked",
    "corrigé à la revue": "corrected during review",
    "Aucune marque sur le bon : remboursement total (règle).": "No mark on the slip: full refund (rule).",
    "{n} article(s) de la commande absent(s) du bon : {names}.": "{n} order item(s) missing from the slip: {names}.",
    "{n} ligne(s) incertaine(s) : la décision peut être {labels}.": "{n} uncertain line(s): the decision could be {labels}.",
    "La décision peut être {labels}.": "The decision could be {labels}.",
    "{n} ligne(s) incertaine(s), sans effet sur la décision.": "{n} uncertain line(s), no effect on the decision.",
    "Aucune ligne d'article lue sur le bon.": "No item line read on the slip.",
    "Commande déjà présente dans un autre import ({other}).": "Order already in another import ({other}).",
    "Tous les articles sont gardés : rien à rembourser.": "All items are kept: nothing to refund.",
    "Page {n} non lue : relancez l'import.": "Page {n} not read: retry the import.",
    "La commande est déjà au statut cible.": "The order is already in the target status.",
    "Validation annulée : la décision a changé depuis, à revoir.": "Approval canceled: the decision has changed since, to review.",
    "Validation annulée : la commande rattachée a changé, à revoir.":
        "Approval canceled: the linked order has changed, to review.",
    "Décision imposée à la revue : {outcome}.": "Decision forced during review: {outcome}.",
    # Application dans la boutique
    "Statut changé : {message}.": "Status changed: {message}.",
    "Le statut cible a changé dans les réglages de la boutique : recalculez les décisions.":
        "The target status changed in the shop settings: recalculate the decisions.",
    "Déjà au statut {status} : rien à envoyer.": "Already in status {status}: nothing to send.",
    "Statut modifié dans la boutique depuis la décision ({before} → {after}) : validation annulée, à revoir.":
        "Status changed in the shop since the decision ({before} → {after}): approval canceled, to review.",
    "Échec : {message}": "Failed: {message}",
    # Boutiques
    "Statut inconnu : importez d'abord les statuts de la boutique": "Unknown status: import the shop statuses first",
    "Les statuts « total » et « partiel » doivent être différents": "The “full” and “partial” statuses must be different",
    "La boutique n'a renvoyé aucun statut": "The shop returned no statuses",
    "Aucune commande trouvée avec ce numéro.": "No order found with this number.",
    "Une commande trouvée.": "One order found.",
    "{n} commandes trouvées : la recherche n'est pas assez précise.": "{n} orders found: the lookup is not precise enough.",
    "WooCommerce demande la clé client et le secret client": "WooCommerce requires the consumer key and consumer secret",
    "Secret client WooCommerce manquant : renseignez-le dans la boutique.":
        "WooCommerce consumer secret missing: enter it in the shop settings.",
    "Boutique injoignable : vérifiez l'adresse.": "Shop unreachable: check the address.",
    "La boutique ne répond pas (délai dépassé).": "The shop is not responding (timeout).",
    "Accès refusé à « {path} » : clé API invalide ou permission manquante.":
        "Access denied to “{path}”: invalid API key or missing permission.",
    "Permission manquante sur « {path} » pour cette clé API.": "Missing permission on “{path}” for this API key.",
    "Webservice introuvable : adresse incorrecte ou webservice désactivé.":
        "Webservice not found: wrong address or webservice disabled.",
    "La boutique redirige l'appel (http → https ?) : utilisez l'adresse exacte.":
        "The shop redirects the call (http → https?): use the exact address.",
    "Connexion réussie : statuts et commandes accessibles.": "Connection successful: statuses and orders accessible.",
    "Numéro invalide : lettres, chiffres, point, tiret ou souligné uniquement.":
        "Invalid number: letters, digits, dot, hyphen or underscore only.",
    "Identifiant de commande invalide : {value}": "Invalid order ID: {value}",
    "La boutique a répondu une erreur {status}": "The shop returned an error {status}",
    "La réponse n'est pas celle d'un webservice PrestaShop.": "The response is not from a PrestaShop webservice.",
    "Recherche non configurée : indiquez le champ de commande à utiliser.":
        "Lookup not configured: specify the order field to use.",
    "Statut {id}": "Status {id}",
    "Sans étiquette SAV": "No SAV tag",
    "Étiquette « {tag} »": "Tag “{tag}”",
    "Permission manquante sur le jeton : {missing}.": "Missing permission on the token: {missing}.",
    "Shopify a refusé la modification : {message}": "Shopify rejected the change: {message}",
    "Accès refusé : jeton d'accès Shopify invalide.": "Access denied: invalid Shopify access token.",
    "Permission manquante : le jeton doit avoir read_orders et write_orders.":
        "Missing permission: the token must have read_orders and write_orders.",
    "La boutique redirige l'appel : utilisez l'adresse xxx.myshopify.com.":
        "The shop redirects the call: use the xxx.myshopify.com address.",
    "Shopify a répondu une erreur {status}.": "Shopify returned an error {status}.",
    "Connexion réussie à « {name} » : commandes accessibles.": "Connected to “{name}”: orders accessible.",
    "Statut inconnu dans la boutique : réimportez les statuts.": "Unknown status in the shop: re-import the statuses.",
    "La réponse n'est pas celle de l'API Shopify.": "The response is not from the Shopify API.",
    "Accès refusé : clé client ou secret WooCommerce invalide.": "Access denied: invalid WooCommerce consumer key or secret.",
    "Permission manquante : la clé WooCommerce doit être en « Lecture/Écriture ».":
        "Missing permission: the WooCommerce key must be “Read/Write”.",
    "API WooCommerce introuvable : adresse incorrecte ou API REST désactivée.":
        "WooCommerce API not found: wrong address or REST API disabled.",
    "Connexion réussie : statuts et commandes accessibles. La clé doit être en Lecture/Écriture pour changer les statuts.":
        "Connection successful: statuses and orders accessible. The key must be Read/Write to change statuses.",
    "La réponse n'est pas celle de l'API WooCommerce.": "The response is not from the WooCommerce API.",
    "API Shopify introuvable : adresse (xxx.myshopify.com) ou version incorrecte.":
        "Shopify API not found: wrong address (xxx.myshopify.com) or version.",
    "Erreur Shopify : {message}": "Shopify error: {message}",
    "Adresse invalide": "Invalid address",
    "L'adresse doit commencer par https://": "The address must start with https://",
    "Nom de champ invalide (lettres, chiffres, _ ou -)": "Invalid field name (letters, digits, _ or -)",
    "Plateforme non prise en charge : {platform}": "Unsupported platform: {platform}",
    "Erreur OpenAI {status}.": "OpenAI error {status}.",
    "Secret illisible : ENCRYPTION_KEY a changé ?": "Unreadable secret: has ENCRYPTION_KEY changed?",
    # Validation des formulaires (erreurs 422)
    "Value error, {message}": "Value error, {message}",
    "Format attendu : retournés/commandés, ex. 1/2": "Expected format: returned/ordered, e.g. 1/2",
}

# Champs des réponses JSON qui portent des messages du serveur.
TEXT_KEYS = frozenset({
    "detail", "msg", "message", "error", "last_error", "reasons", "blockers", "evidence", "note",
    "review_note", "apply_message", "plan_name",
    "current_status_name", "target_status_name", "from_status_name", "to_status_name", "current_state_name",
})

# Variables toujours numériques : le modèle ne s'applique qu'à un nombre (« Statut 12 », pas « Statut perso »).
NUMERIC = frozenset({"id", "n", "status", "needed", "available", "maximum", "common", "total"})

_EXACT: dict[str, str] = {}
_PATTERNS: list[tuple[re.Pattern[str], str]] = []


def _compile() -> None:
    for fr, en in CATALOG.items():
        names = re.findall(r"\{(\w+)\}", fr)
        if not names:
            _EXACT[fr] = en
            continue
        regex = ""
        for part in re.split(r"(\{\w+\})", fr):
            m = re.fullmatch(r"\{(\w+)\}", part)
            if m:
                regex += f"(?P<{m.group(1)}>\\d+)" if m.group(1) in NUMERIC else f"(?P<{m.group(1)}>.+?)"
            else:
                regex += re.escape(part)
        _PATTERNS.append((re.compile(regex, re.S), en))
    # Les modèles les plus longs (les plus précis) d'abord.
    _PATTERNS.sort(key=lambda p: len(p[0].pattern), reverse=True)


_compile()


def translate(text: str, lang: Lang | None = None) -> str:
    """Traduit un message du serveur ; tout texte inconnu est rendu tel quel."""
    if (lang or current_lang.get()) != "en" or not text:
        return text
    if text in _EXACT:
        return _EXACT[text]
    for pattern, en in _PATTERNS:
        m = pattern.fullmatch(text)
        if m:
            return re.sub(r"\{(\w+)\}", lambda v: translate(m.group(v.group(1)), "en"), en)
    return text


def _is_named_status(obj: dict[str, Any]) -> bool:
    # Formule (nom + pages) ou statut de boutique (nom + external_id) : leur « name » vient du serveur.
    return "pages_per_month" in obj or "external_id" in obj


def translate_payload(value: Any, key: str | None = None, parent: dict[str, Any] | None = None) -> Any:
    if isinstance(value, dict):
        return {k: translate_payload(v, k, value) for k, v in value.items()}
    if isinstance(value, list):
        return [translate_payload(v, key, parent) for v in value]
    if isinstance(value, str) and key is not None:
        if key in TEXT_KEYS or (key in ("name", "description") and parent is not None and _is_named_status(parent)):
            return translate(value, "en")
    return value


class LanguageMiddleware:
    """Lit Accept-Language et traduit les réponses JSON en anglais si demandé."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        lang = parse_accept_language(headers.get(b"accept-language", b"").decode("latin-1"))
        token = current_lang.set(lang)
        try:
            if lang != "en":
                await self.app(scope, receive, send)
                return
            await self.app(scope, receive, _JsonTranslator(send))
        finally:
            current_lang.reset(token)


class _JsonTranslator:
    """Retient une réponse JSON, la traduit puis l'envoie ; laisse passer les autres."""

    def __init__(self, send: Send) -> None:
        self.send = send
        self.start: Message | None = None
        self.chunks: list[bytes] = []

    async def __call__(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            content_type = next((v for k, v in message.get("headers", []) if k.lower() == b"content-type"), b"")
            if content_type.startswith(b"application/json"):
                self.start = message
                return
            await self.send(message)
            return
        if message["type"] != "http.response.body" or self.start is None:
            await self.send(message)
            return
        self.chunks.append(message.get("body", b""))
        if message.get("more_body"):
            return
        body = b"".join(self.chunks)
        try:
            body = json.dumps(translate_payload(json.loads(body)), ensure_ascii=False, separators=(",", ":")).encode()
        except ValueError:
            pass
        headers = [(k, v) for k, v in self.start.get("headers", []) if k.lower() != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode()))
        await self.send({**self.start, "headers": headers})
        await self.send({"type": "http.response.body", "body": body})
