"""organisations rattachées à l'abonnement d'une autre

Revision ID: e52b7f0a9c13
Revises: a3f0c8d41b77
Create Date: 2026-12-28
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'e52b7f0a9c13'
down_revision: str | None = 'a3f0c8d41b77'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('tenants', sa.Column('parent_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_tenants_parent_id_tenants'), 'tenants', 'tenants', ['parent_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index(op.f('ix_tenants_parent_id'), 'tenants', ['parent_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_tenants_parent_id'), table_name='tenants')
    op.drop_constraint(op.f('fk_tenants_parent_id_tenants'), 'tenants', type_='foreignkey')
    op.drop_column('tenants', 'parent_id')
