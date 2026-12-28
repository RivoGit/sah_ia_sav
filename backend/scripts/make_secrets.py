"""Premier lancement Docker : crée les secrets manquants dans /secrets, sans jamais en remplacer un.

- db_password, secret_key, encryption_key : lus par l'application et par PostgreSQL ;
- admin_password : compte administrateur, recopié dans ACCES_ADMIN.txt pour être lu par une personne ;
- pgadmin/ : mot de passe et connexion toute prête de pgAdmin.

Perdre `encryption_key` rend illisibles les clés API des boutiques : ce dossier est à sauvegarder avec la base.
"""

import json
import os
import secrets
import shutil
import sys
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(os.environ.get("SECRETS_DIR", "/secrets"))
APP_UID, POSTGRES_GID, PGADMIN_UID = 10001, 70, 5050
# Sans caractères qui se confondent (0/O, 1/l/I) : ce mot de passe est recopié à la main.
READABLE = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def readable_password() -> str:
    return "-".join("".join(secrets.choice(READABLE) for _ in range(5)) for _ in range(4))


def own(path: Path, mode: int, uid: int = 0, gid: int = 0) -> None:
    try:
        os.chown(path, uid, gid)
        path.chmod(mode)
    except (OSError, AttributeError) as exc:  # dossier Windows ou macOS partagé avec Docker Desktop
        print(f"Droits non modifiés sur {path.name} : {exc}", file=sys.stderr)


def keep(name: str, make, mode: int = 0o440, uid: int = APP_UID, gid: int = POSTGRES_GID) -> str:
    path = ROOT / name
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        path.write_text(make(), encoding="utf-8")
        print(f"Secret créé : {name}")
    own(path, mode, uid, gid)
    return path.read_text(encoding="utf-8").strip()


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    database = keep("db_password", lambda: secrets.token_urlsafe(32))
    keep("secret_key", lambda: secrets.token_urlsafe(64), 0o400, gid=0)
    keep("encryption_key", lambda: Fernet.generate_key().decode(), 0o400, gid=0)
    admin = keep("admin_password", readable_password, 0o400, gid=0)
    if os.name != "nt":
        ROOT.chmod(0o755)  # reste au propriétaire du projet, qui doit pouvoir lire ACCES_ADMIN.txt

    pgadmin = ROOT / "pgadmin"
    pgadmin.mkdir(exist_ok=True)
    console = keep("pgadmin/pgadmin_password", readable_password, 0o400, PGADMIN_UID, 0)
    (pgadmin / "servers.json").write_text(json.dumps({"Servers": {"1": {
        "Name": "SAH-IA SAV", "Group": "Serveurs", "Host": "db", "Port": 5432, "MaintenanceDB": "sahia_sav",
        "Username": "sahia", "SSLMode": "prefer", "PassFile": "/.pgpass",
    }}}, indent=2), encoding="utf-8")
    (pgadmin / "pgpass").write_text(f"db:5432:*:sahia:{database}\n", encoding="utf-8")
    for name in ("servers.json", "pgpass"):
        own(pgadmin / name, 0o400, PGADMIN_UID)
    own(pgadmin, 0o500, PGADMIN_UID)

    card = ROOT / "ACCES_ADMIN.txt"
    if not card.exists():
        card.write_text(
            "SAH-IA SAV Remboursement : accès créés au premier lancement\n\n"
            "APPLICATION (administrateur de la plateforme)\n"
            f"  E-mail       : {os.environ.get('ADMIN_EMAIL', 'admin@sahaza-group.com')}\n"
            f"  Mot de passe : {admin}\n\n"
            "PGADMIN (http://127.0.0.1:5050 depuis le serveur)\n"
            f"  E-mail       : {os.environ.get('PGADMIN_EMAIL', 'admin@sahaza-group.com')}\n"
            f"  Mot de passe : {console}\n\n"
            "Changez le mot de passe de l'application dans Paramètres, puis supprimez ce fichier.\n",
            encoding="utf-8",
        )
        print("Accès administrateur écrits dans secrets/ACCES_ADMIN.txt")
    # Lisible par le propriétaire du dossier sur le serveur, et par lui seul.
    owner = ROOT.stat()
    own(card, 0o600, owner.st_uid, owner.st_gid)

    storage = Path("/data/storage")
    if storage.is_dir():
        shutil.chown(storage, APP_UID, APP_UID)


if __name__ == "__main__":
    main()
