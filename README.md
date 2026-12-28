# SAH-IA SAV Remboursement

Outil SaaS de service après-vente : lecture des bons de retour (PDF, photos ou scans), décision de remboursement
**total / partiel** par commande, puis mise à jour du statut dans la boutique e-commerce
(PrestaShop, WooCommerce ou Shopify), avec abonnements et crédits à l'usage.

| Partie | Techno | Dossier |
|---|---|---|
| API | FastAPI, SQLAlchemy 2 (async), Alembic | `backend/` |
| Base | PostgreSQL (`sav_base`) | — |
| Interface | React + TypeScript (Vite), TanStack Query | `frontend/` |
| Déploiement | Docker Compose, Caddy, pgAdmin | `docker-compose.yml` |

## État : étapes A à J

- Organisations (multi-clients), utilisateurs, rôles : Propriétaire, Administrateur, Agent SAV, Lecture seule.
  Les rôles Administrateur et Propriétaire ne sont attribués que par l'administrateur de la plateforme
  (console `/plateforme`, bouton « Rôles ») ; une organisation gère elle-même ses agents et lectures seules.
- Connexion par jeton JWT, changement d'organisation, changement de mot de passe.
- Gestion des utilisateurs de l'organisation, journal des actions (`audit_logs`).
- Interface aux couleurs Sahaza Group : connexion, tableau de bord, utilisateurs, paramètres.
- Boutiques PrestaShop : adresse + clé webservice chiffrée (`ENCRYPTION_KEY`), test de connexion,
  import des statuts (`order_states`), choix des statuts « total » et « partiel », test
  de la recherche de commande : ID, référence et numéro marketplace sont toujours essayés tous les trois.
  Le champ qui contient le numéro marketplace est facultatif ; vide, les champs habituels sont essayés
  (PrestaShop : `note`), et un champ absent de la boutique n'empêche pas les autres méthodes.

- Imports de bons en PDF, ou en photos et scans (JPG, PNG, WebP, TIFF multipage, BMP, GIF, HEIC) :
  un ou plusieurs fichiers par bon, assemblés dans l'ordre en un seul PDF (photo redressée selon l'EXIF,
  ramenée à la taille d'une page A4). Puis découpage en pages, lecture de chaque page par OpenAI (sortie JSON stricte) :
  tous les numéros de la page, chaque ligne d'article (EAN, quantité) et sa marque manuscrite (R, G, ok…).
- Détection intelligente de la commande : les numéros sont classés par règles fixes (forme, place, libellé,
  avis de l'IA), puis essayés dans la boutique avec chaque méthode (ID, référence, champ marketplace).
  Une commande n'est « confirmée » que si elle est unique et recoupée par un EAN, une référence d'article
  ou le total ; sinon « probable », « plusieurs commandes » ou « introuvable », à vérifier. Ce qui a marché
  est mémorisé par boutique et essayé en premier la fois suivante.
- Lecture multilingue : libellés compris dans leur langue (allemand, français, italien, espagnol, polonais…).
  Un numéro court du tableau de commande (« 6 »), même sous « Kunden-Nr » ou « Numero cliente », est essayé comme
  ID de commande. Si la référence, les articles ou le total diffèrent, la commande reste « probable » et l'agent
  la confirme en un clic.
- Décision par commande (règles fixes, sans IA) : R = remboursé, G / ok = gardé ; toutes les lignes en R →
  total ; ligne vide à côté de lignes en R → gardée, donc partiel ; aucune marque sur tout le bon → total
  (même si un article de la commande n'est pas sur le bon) ;
  tout est gardé → rien à faire. Une ligne douteuse (marque illisible ou lue avec moins de 80 % de certitude,
  quantité « 2* » sans fraction, article de la commande absent du bon, sauf si le bon ne porte que des R ou aucune marque) n'envoie en vérification que si elle
  peut changer la décision.
  Une commande n'est « prête » que si elle est confirmée dans la boutique, que le statut cible est choisi et
  qu'elle n'apparaît dans aucun autre import. Bouton « Recalculer les décisions » après un changement de réglage.
- Revue (agent SAV et plus) : corriger une marque (R / G, fraction « 1/2 ») depuis la liste ou à côté de l'image
  de la page, rattacher à la main la bonne commande (ID, référence ou n° marketplace), puis valider, écarter,
  ou trancher « total / partiel » quand le bon ne suffit pas. Validation groupée des commandes prêtes.
  Les choix de revue survivent au recalcul ; une validation est annulée si la décision change. Tout est journalisé.
- Application dans la boutique : seules les commandes validées. Un essai à blanc relit d'abord le statut actuel
  de chaque commande (rien n'est écrit), puis l'envoi réel ajoute une ligne à `order_histories`. Commande déjà au
  statut cible → rien n'est envoyé ; statut modifié dans la boutique depuis la décision → rien n'est envoyé et la
  validation est annulée ; erreur → conservée et relançable. Une commande appliquée est figée.
  L'e-mail client lié au statut est désactivé par défaut (réglage par boutique).

- Liste des imports : recherche par fichier, ID ou référence de commande, n° Zalando ; onglets par situation avec
  compteurs ; filtres boutique, personne et période (gardés dans l'adresse) ; tri, pages, prochaine étape par bon,
  suppression de plusieurs bons (administrateurs).
- Historique (`GET /imports/history`, lu dans `audit_logs`) : qui a fait quoi et quand, statut avant → après de chaque
  commande et motif des échecs, même pour un bon supprimé ; mêmes filtres, export CSV. Chacun ne voit que les
  boutiques auxquelles il a accès. Les essais à blanc n'y figurent pas. Un administrateur peut effacer une ligne, les
  lignes filtrées ou tout l'historique (`DELETE /imports/history`) : c'est définitif, et une ligne en garde la trace.

Droits de la clé webservice PrestaShop : `order_states` (GET), `orders` (GET), `order_histories` (GET, POST).

### Inscription, utilisateurs et accès (étape G)

- Inscription en libre-service (`/inscription`) : crée l'organisation, son propriétaire, la formule d'essai et
  les crédits offerts. L'adresse e-mail doit être confirmée (lien valable 3 jours) avant de déposer un bon.
  Sans serveur SMTP (`SMTP_HOST`), le lien est écrit dans le journal du serveur et, en développement,
  un bouton « Confirmer (développement) » l'ouvre directement.
- Suppression de son compte (Paramètres, `POST /auth/delete-account`, mot de passe redemandé) : seul dans son
  organisation, elle est effacée avec le compte (bons, images, boutiques, crédits, historique) et l'abonnement Stripe
  s'arrête tout de suite ; sinon le travail reste, sans le nom de la personne. Refusé au seul propriétaire d'une
  organisation qui a d'autres utilisateurs, au dernier administrateur de la plateforme, et pendant une lecture.
- Chaque organisation ne voit que ses données. En plus, un agent ou un utilisateur en lecture seule peut être
  limité à certaines boutiques (page Utilisateurs) : il ne voit que les imports et commandes de ces boutiques.
- Un utilisateur peut appartenir à plusieurs organisations : à sa création (`POST /members`, `tenant_ids`), on coche
  celles qu'il verra, puis les boutiques de chacune. Un administrateur ne propose que ses organisations ;
  l'administrateur de la plateforme, toutes. Un compte déjà existant est rattaché et garde son mot de passe.
- Organisations en plus (Paramètres → Mes organisations, `POST /tenant/organisations`) : à partir de la formule Starter,
  autant que d'utilisateurs dans la formule (Starter 3, Pro 10, Business sans limite), aucune en essai ; sans limite pour
  l'administrateur de la plateforme. Elles partagent l'abonnement, les crédits et les limites de celle qui les a créées
  (`tenants.parent_id`) ; une même personne n'y compte qu'une fois.
- Console de la plateforme (`/plateforme`, réservée aux comptes `is_superadmin`) : toutes les organisations,
  leur formule, leurs crédits et leur consommation ; offrir des crédits, régler une formule à la main
  (Business sur devis, limites sur mesure), bloquer un accès.

### Crédits à l'usage (étape H)

- **1 crédit = 1 page lue par l'IA.** Le crédit est débité juste avant la lecture et rendu si la page n'a pas pu
  être lue (erreur OpenAI, image illisible, arrêt du serveur). Le recalcul, la revue, les corrections et
  l'application dans la boutique sont gratuits.
- Le dépôt d'un PDF est refusé (402) s'il n'y a pas assez de crédits pour toutes ses pages.
- Les crédits sont rangés par lots (essai, mois de formule, recharge, offerts) ; les lots qui expirent le plus
  tôt sont consommés en premier. Chaque mouvement est inscrit dans le journal des crédits (page Abonnement).
- En développement, une nouvelle organisation reçoit `DEV_TRIAL_CREDITS` (10 000) au lieu des pages d'essai (50).
  Pour en offrir à une organisation existante :
  `.venv\Scripts\python -m scripts.grant_credits --tenant galerie-chic --amount 10000`
- **Plateforme → Abonnements et Réglages** (super-administrateur) : formules, recharge, essai, inscriptions, contact,
  limites d'import et modèle de lecture. Ces valeurs, en base (`platform_settings`), remplacent celles du `.env`
  (`TRIAL_CREDITS`, `ALLOW_SIGNUP`, `STRIPE_PRICE_…`, `MAX_UPLOAD_MB`, `OPENAI_MODEL`…). Les clés secrètes restent dans le `.env`.
- **Prix d'OpenAI :** relevés tout seuls au début de chaque mois (`app/services/ai_prices.py`) sur la page de tarifs publique
  d'OpenAI, avec le taux de change de la Banque centrale européenne ; sans clé ni coût. En cas d'échec, les derniers prix
  restent et un nouvel essai a lieu le lendemain. Bouton « Vérifier maintenant » dans Plateforme → Réglages. Quand un
  prix change, l'administrateur de la plateforme, et lui seul, voit un bandeau latéral jusqu'à ce qu'il clique « J'ai vu ».
  La liste des modèles proposés, elle, reste dans `app/extraction/models.py`.
- Le coût par crédit est estimé, puis mesuré dès qu'un modèle a lu 20 pages.

- **Administrateur de la plateforme :** crédits illimités pour l'organisation dont il est propriétaire (pages comptées, jamais
  décomptées).

### Abonnements et paiement (étape I)

| Formule | Prix HT | Pages / mois | Boutiques | Utilisateurs |
|---|---|---|---|---|
| Essai | gratuit | 50 offertes (une fois) | 1 | 2 |
| Starter | 39 €/mois | 500 | 2 | 3 |
| Pro | 99 €/mois | 1 500 | 5 | 10 |
| Business | sur devis | sur mesure | illimité | illimité |
| Recharge | 35 € | +500 (valables 12 mois) | — | — |

- Les pages du mois expirent à la fin de la période ; un passage à une formule supérieure complète le quota
  du mois (une seule fois par période). Le propriétaire achète, change de formule ou résilie (fin de période).
- **Stripe** (`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_PRO`,
  `STRIPE_PRICE_PACK`) : page de paiement Stripe Checkout et espace client Stripe (carte, factures).
  Les moyens de paiement (cartes Visa / Mastercard, PayPal, SEPA, Apple Pay, Google Pay…) s'activent dans le
  tableau de bord Stripe. Webhook à déclarer sur `https://<api>/api/v1/billing/webhooks/stripe` avec les
  événements `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`,
  `customer.subscription.updated`, `customer.subscription.deleted`. Les crédits ne sont attribués qu'à la
  confirmation de Stripe, une seule fois par facture.
- **Sans clé Stripe en développement**, les paiements sont simulés (aucun prélèvement) : page de paiement factice
  et bouton « Simuler le mois suivant ». La simulation est impossible hors `ENVIRONMENT=development`.

### Autres boutiques (étape J)

- **WooCommerce** : clé client + secret client (API REST, droits Lecture/Écriture). Les statuts sont lus dans la
  boutique (y compris ceux ajoutés par une extension). Recherche par ID, numéro de commande ou champ / clé « meta »
  (ex. `_zalando_order_id`). Les e-mails liés aux statuts suivent les réglages WooCommerce.
- **Shopify** : jeton d'une application personnalisée (`read_orders`, `write_orders`), API Admin GraphQL
  (`SHOPIFY_API_VERSION`). Shopify n'a pas de statut personnalisable : l'action est une étiquette posée sur la
  commande (`SAV-Remboursement-total` ou `SAV-Remboursement-partiel`). Recherche par numéro (#1001), ID,
  attribut de commande, note ou étiquettes. Les EAN viennent du code-barres des variantes.

### Tenue en charge et sécurité

- **Lecture des bons hors du serveur web :** file d'attente dans PostgreSQL (`app/services/queue.py`), lue par un ou plusieurs
  `python -m app.worker`. Les organisations passent à tour de rôle ; un bon interrompu reprend sans relire ni débiter deux fois
  les pages déjà lues. En local (`WORKER_MODE=inline`, par défaut), le serveur lit les bons lui-même.
- **Listes rapides à gros volume :** totaux tenus à jour sur chaque bon, table `import_numbers` indexée pour la recherche par
  numéro, index adaptés à chaque écran, listes paginées.
- **Comptes :** essais de connexion limités, sessions fermées quand le mot de passe change, secrets d'exemple refusés en production.
- **Réseau :** une adresse de boutique ne peut pas viser le réseau interne du serveur (`app/core/network.py`), en-têtes de
  sécurité, taille des envois limitée, pages géantes réduites avant lecture.

## Déploiement avec Docker

Voir [DEPLOIEMENT.md](DEPLOIEMENT.md) : `docker compose up -d --build` lance le site, l'API, la lecture des bons, PostgreSQL et
pgAdmin, et crée le compte administrateur (mot de passe dans `secrets/ACCES_ADMIN.txt`).

## Installation (sans Docker)

Prérequis : Python 3.12, Node 22, PostgreSQL avec une base `sav_base`.

### 1. Backend

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env   # puis renseigner DATABASE_URL, SECRET_KEY, ENCRYPTION_KEY et OPENAI_API_KEY
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m scripts.create_admin --tenant "Galerie-Chic" --email vous@exemple.com --name "Prénom Nom"
.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

Documentation de l'API (mode développement) : http://localhost:8000/docs

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Application : http://localhost:5173 (les appels `/api` sont relayés vers le port 8000).

### Tests

```powershell
cd backend
.venv\Scripts\python -m pytest
```

Les tests utilisent une base SQLite en mémoire, de faux serveurs (PrestaShop, WooCommerce, Shopify, Stripe) et un faux lecteur IA : ils ne touchent
pas à `sav_base` et n'appellent jamais OpenAI. Les fichiers importés sont rangés dans `backend/storage/` (non versionné).

## Feuille de route

- ~~**B** — Connexion PrestaShop, statuts, recherche de commande.~~ Fait.
- ~~**C** — Import des PDF, lecture des lignes, détection et confirmation des commandes.~~ Fait.
- ~~**D** à **F** — Décisions, revue, application dans la boutique.~~ Fait.
- ~~**G** à **J** — Inscription, accès par boutique, crédits, abonnements Stripe, WooCommerce et Shopify.~~ Fait.
- À faire avant la mise en ligne : compte Stripe réel (société éligible), serveur SMTP, tests sur une vraie
  boutique WooCommerce / Shopify, export CSV, import des bons depuis Gmail.
