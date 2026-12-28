"""boutiques et statuts

Revision ID: 66c0bce0300e
Revises: 4571fd375ec9
Create Date: 2026-12-08 10:49:58.062959
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '66c0bce0300e'
down_revision: str | None = '4571fd375ec9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('shops',
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('platform', sa.Enum('prestashop', name='platform', native_enum=False, length=30), nullable=False),
    sa.Column('base_url', sa.String(length=500), nullable=False),
    sa.Column('api_key_encrypted', sa.Text(), nullable=False),
    sa.Column('api_key_hint', sa.String(length=16), nullable=False),
    sa.Column('lookup_mode', sa.Enum('field', 'id', 'reference', name='lookup_mode', native_enum=False, length=20), nullable=False),
    sa.Column('lookup_field', sa.String(length=64), nullable=False),
    sa.Column('lookup_match', sa.Enum('exact', 'contains', name='lookup_match', native_enum=False, length=20), nullable=False),
    sa.Column('status_total_id', sa.Integer(), nullable=True),
    sa.Column('status_partial_id', sa.Integer(), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_check_ok', sa.Boolean(), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('states_synced_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_shops_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_shops'))
    )
    op.create_index(op.f('ix_shops_tenant_id'), 'shops', ['tenant_id'], unique=False)
    op.create_table('shop_order_states',
    sa.Column('shop_id', sa.Uuid(), nullable=False),
    sa.Column('external_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('color', sa.String(length=20), nullable=True),
    sa.Column('paid', sa.Boolean(), nullable=False),
    sa.Column('shipped', sa.Boolean(), nullable=False),
    sa.Column('delivered', sa.Boolean(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], name=op.f('fk_shop_order_states_shop_id_shops'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_shop_order_states')),
    sa.UniqueConstraint('shop_id', 'external_id', name='uq_shop_order_states_shop_external')
    )
    op.create_index(op.f('ix_shop_order_states_shop_id'), 'shop_order_states', ['shop_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_shop_order_states_shop_id'), table_name='shop_order_states')
    op.drop_table('shop_order_states')
    op.drop_index(op.f('ix_shops_tenant_id'), table_name='shops')
    op.drop_table('shops')
