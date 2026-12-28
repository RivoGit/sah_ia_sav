"""Tableau de bord : ce qui attend une action, le mois en cours et les derniers bons."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import and_, case, func, select

from app.api.deps import Context, SessionDep, require_role
from app.models import (
    DecisionState,
    ImportBatch,
    ImportOrder,
    ImportStatus,
    Role,
    Shop,
)
from app.schemas.dashboard import DashboardOut, MonthOut, RecentImportOut, TodoOut
from app.services.credits import month_start

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

ViewerCtx = Annotated[Context, Depends(require_role(Role.viewer))]

RECENT = 5


def _count(condition):
    return _sum(case((condition, 1), else_=0))


def _sum(value):
    return func.coalesce(func.sum(value), 0)


@router.get("", response_model=DashboardOut)
async def dashboard(ctx: ViewerCtx, session: SessionDep) -> DashboardOut:
    since = month_start()
    visible = and_(ImportBatch.tenant_id == ctx.tenant.id, ctx.shop_clause(ImportBatch.shop_id))

    shops = await session.scalar(
        select(func.count(Shop.id)).where(
            Shop.tenant_id == ctx.tenant.id, Shop.is_active.is_(True), ctx.shop_clause(Shop.id)
        )
    )
    in_month = ImportBatch.created_at >= since

    def month_sum(column):
        return _sum(case((in_month, column), else_=0))

    # Un seul passage sur les bons : leurs totaux sont déjà tenus à jour (app/models/summary.py).
    row = (
        await session.execute(
            select(
                func.count(ImportBatch.id),
                _count(ImportBatch.status.in_([ImportStatus.queued, ImportStatus.processing])),
                _sum(ImportBatch.ready_count),
                _sum(ImportBatch.review_count),
                _sum(ImportBatch.approved_count),
                _sum(ImportBatch.issue_count),
                _count(in_month),
                *(month_sum(c) for c in (
                    ImportBatch.page_count, ImportBatch.order_count, ImportBatch.total_count,
                    ImportBatch.partial_count, ImportBatch.kept_count, ImportBatch.unsure_count,
                )),
            ).where(visible)
        )
    ).one()
    imports, reading, *todo = (int(v) for v in row[:6])
    month_imports, month_pages, *month = (int(v) for v in row[6:])
    applied_month = await session.scalar(
        select(func.count(ImportOrder.id))
        .join(ImportBatch, ImportBatch.id == ImportOrder.import_id)
        .where(visible, ImportBatch.applied_count > 0, ImportBatch.updated_at >= since,
               ImportOrder.state == DecisionState.applied, ImportOrder.applied_at >= since)
    )

    rows = (
        await session.execute(
            select(ImportBatch, Shop.name)
            .outerjoin(Shop, Shop.id == ImportBatch.shop_id)
            .where(visible)
            .order_by(ImportBatch.created_at.desc())
            .limit(RECENT)
        )
    ).all()

    return DashboardOut(
        shops=shops or 0,
        imports=imports,
        todo=TodoOut(
            reading=reading, to_validate=todo[0], to_review=todo[1], to_apply=todo[2], apply_issues=todo[3]
        ),
        month=MonthOut(
            since=since,
            imports=month_imports,
            pages=month_pages,
            orders=month[0],
            total=month[1],
            partial=month[2],
            kept=month[3],
            undetermined=month[4],
            applied=applied_month or 0,
        ),
        recent=[
            RecentImportOut(
                id=batch.id,
                filename=batch.filename,
                shop_name=shop_name,
                status=batch.status,
                page_count=batch.page_count,
                orders=batch.order_count,
                pending=batch.ready_count + batch.review_count + batch.approved_count,
                applied=batch.applied_count,
                created_at=batch.created_at,
            )
            for batch, shop_name in rows
        ],
    )
