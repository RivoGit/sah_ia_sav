"""Point d'entrée du conteneur : charge les secrets de /secrets puis lance la commande demandée.

Les secrets passent ainsi par des fichiers, pas par la configuration Docker (visible avec « docker inspect »).
"""

import os
import sys
from pathlib import Path
from urllib.parse import quote


def load() -> None:
    root = Path(os.environ.get("SECRETS_DIR", "/secrets"))
    for name in ("secret_key", "encryption_key"):
        path = root / name
        if name.upper() not in os.environ and os.access(path, os.R_OK):
            os.environ[name.upper()] = path.read_text(encoding="utf-8").strip()
    password = root / "db_password"
    if "DATABASE_URL" not in os.environ and "DB_HOST" in os.environ and os.access(password, os.R_OK):
        env = os.environ
        env["DATABASE_URL"] = (
            f"postgresql+asyncpg://{quote(env['DB_USER'])}:{quote(password.read_text(encoding='utf-8').strip())}"
            f"@{env['DB_HOST']}:{env.get('DB_PORT', '5432')}/{env['DB_NAME']}"
        )


if __name__ == "__main__":
    load()
    os.execvp(sys.argv[1], sys.argv[1:])
