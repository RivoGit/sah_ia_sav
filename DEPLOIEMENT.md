# Déployer avec Docker

Il faut un serveur Linux (2 processeurs et 4 Go de mémoire au minimum) avec Docker et son module Compose.

## Premier lancement

```bash
git clone https://github.com/RivoGit/sah_ia_sav.git
cd sah_ia_sav
cp .env.example .env      # puis renseigner OPENAI_API_KEY, et le nom de domaine si vous en avez un
docker compose up -d --build
```

L'application crée elle-même ses secrets, la base, et le compte administrateur **admin@sahaza-group.com**.
Le mot de passe est écrit dans un fichier texte sur le serveur :

```bash
cat secrets/ACCES_ADMIN.txt
```

Changez-le ensuite dans *Paramètres*, puis supprimez ce fichier. Les déploiements suivants ne touchent plus à ce compte.
Il a des crédits illimités : les pages qu'il fait lire sont comptées, jamais décomptées.

| Service | Rôle | Accès |
|---|---|---|
| `web` | site, HTTPS, compression | port 80 et 443 |
| `api` | application | interne |
| `worker` | lecture des bons par l'IA | interne |
| `db` | PostgreSQL 18 | interne |
| `pgadmin` | navigation dans la base | http://127.0.0.1:5050, depuis le serveur seulement |

## HTTPS

Dans `.env`, avec un nom de domaine qui pointe vers le serveur et les ports 80 et 443 ouverts :

```
SITE_ADDRESS=sav.exemple.com
PUBLIC_URL=https://sav.exemple.com
```

Le certificat est obtenu et renouvelé tout seul. Sans HTTPS, les mots de passe circulent en clair : à réserver aux essais.
Si un autre serveur web occupe déjà le port 80, changez `HTTP_PORT` et `HTTPS_PORT`, et indiquez son adresse dans
`TRUSTED_PROXIES`.

## pgAdmin

pgAdmin donne accès à toutes les données : il n'écoute que sur le serveur lui-même. Depuis votre ordinateur, ouvrez un tunnel :

```bash
ssh -L 5050:127.0.0.1:5050 utilisateur@votre-serveur
```

puis http://127.0.0.1:5050. L'adresse et le mot de passe sont dans `ACCES_ADMIN.txt`, et la connexion « SAH-IA SAV » est déjà prête.

## Mettre à jour

```bash
git pull
docker compose up -d --build
```

La base est mise à jour avant le redémarrage. Les bons en cours de lecture reprennent où ils en étaient, sans être débités deux fois.

## Sauvegarder

Trois choses, à garder ensemble : la base, les fichiers importés et le dossier `secrets` (sans lui, les clés API des boutiques
sont illisibles).

```bash
docker compose exec -T db pg_dump -U sahia -Fc sahia_sav > sauvegarde-$(date +%F).dump
docker compose run --rm --no-deps -T --entrypoint tar api -C /data -cz storage > fichiers-$(date +%F).tar.gz
sudo tar -czf secrets-$(date +%F).tar.gz secrets
```

Restaurer la base : `docker compose exec -T db pg_restore -U sahia -d sahia_sav --clean --if-exists < sauvegarde.dump`

## Tenir une charge plus forte

Tout se règle dans `.env`, puis `docker compose up -d` :

- **Plus d'utilisateurs :** `API_PROCESSES` (environ un par processeur).
- **Plus de bons lus en même temps :** `READERS` (nombre de lecteurs) et `WORKER_IMPORTS` (bons par lecteur). La vraie limite
  est alors le débit autorisé par votre compte OpenAI.
- **Plus de données :** `DB_SHARED_BUFFERS` à 25 % de la mémoire du serveur, `DB_CACHE_SIZE` à 70 %.
- Connexions à la base : `(API_PROCESSES + READERS) × 20` doit rester sous `DB_MAX_CONNECTIONS`.

Les images des bons restent sur le disque (environ 0,5 Mo par page) : prévoir la place.

## En cas de souci

```bash
docker compose ps -a              # état de chaque service
docker compose logs --tail 100 api worker migrate
bash docker/essai.sh              # vérifie le site, la connexion, les protections et pgAdmin
```

- *Mot de passe administrateur perdu :* en choisir un nouveau : `docker compose run --rm api python -m scripts.reset_password admin@sahaza-group.com`
- *Inscriptions sans e-mail reçu :* sans serveur SMTP, le lien de confirmation est dans `docker compose logs api`.
