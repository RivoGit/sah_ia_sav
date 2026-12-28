from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.api.deps import SessionDep
from app.core.config import get_settings

router = APIRouter(tags=["santé"])


@router.get("/health")
async def health(session: SessionDep, response: Response) -> dict:
    try:
        await session.execute(text("SELECT 1"))
        db = "ok"
    except Exception:  # noqa: BLE001 - on veut juste signaler l'état
        db = "indisponible"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if db == "ok" else "degraded", "app": get_settings().app_name, "database": db}
