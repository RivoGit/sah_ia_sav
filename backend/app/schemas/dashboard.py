import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.imports import ImportStatus


class TodoOut(BaseModel):
    """Ce qui attend une action, toutes périodes confondues."""

    reading: int  # imports en attente ou en cours de lecture
    to_validate: int  # décisions sûres, à valider
    to_review: int  # décisions à vérifier par un humain
    to_apply: int  # décisions validées, pas encore appliquées dans la boutique
    apply_issues: int  # application en échec ou statut changé entre-temps


class MonthOut(BaseModel):
    """Commandes des bons déposés depuis le 1er du mois."""

    since: datetime
    imports: int
    pages: int
    orders: int
    total: int
    partial: int
    kept: int
    undetermined: int
    applied: int  # statuts changés dans la boutique ce mois-ci


class RecentImportOut(BaseModel):
    id: uuid.UUID
    filename: str
    shop_name: str | None
    status: ImportStatus
    page_count: int
    orders: int
    pending: int  # décisions à valider, à vérifier ou à appliquer
    applied: int
    created_at: datetime


class DashboardOut(BaseModel):
    shops: int
    imports: int
    todo: TodoOut
    month: MonthOut
    recent: list[RecentImportOut]
