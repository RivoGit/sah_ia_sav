from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings

_settings = get_settings()



def engine_options(settings: Settings) -> dict:
    if not settings.database_url.startswith("postgresql"):
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": 15,  # au-delà, réponse « serveur très sollicité » plutôt qu'une attente sans fin
        "pool_recycle": 1800,
        "connect_args": {
            "server_settings": {
                "application_name": "sahia-sav",
                "statement_timeout": str(settings.db_statement_timeout * 1000),
                "idle_in_transaction_session_timeout": "60000",
                # Une organisation peut avoir mille fois plus de lignes qu'une autre : plan choisi à chaque fois.
                "plan_cache_mode": "force_custom_plan",
                "jit": "off",
            }
        },
    }


engine = create_async_engine(
    _settings.database_url, echo=_settings.sql_echo, pool_pre_ping=True, **engine_options(_settings)
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """Pour les traitements en tâche de fond, qui ouvrent leurs propres sessions."""
    return SessionLocal
