"""imports pages lignes apprentissage

Revision ID: 44b6e7799e44
Revises: 66c0bce0300e
Create Date: 2026-12-08 11:08:20.280970
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '44b6e7799e44'
down_revision: str | None = '66c0bce0300e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('imports',
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('shop_id', sa.Uuid(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('file_sha256', sa.String(length=64), nullable=False),
    sa.Column('file_size', sa.Integer(), nullable=False),
    sa.Column('page_count', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('queued', 'processing', 'done', 'failed', name='import_status', native_enum=False, length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_imports_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], name=op.f('fk_imports_shop_id_shops'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_imports_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_imports'))
    )
    op.create_index(op.f('ix_imports_file_sha256'), 'imports', ['file_sha256'], unique=False)
    op.create_index(op.f('ix_imports_shop_id'), 'imports', ['shop_id'], unique=False)
    op.create_index(op.f('ix_imports_tenant_id'), 'imports', ['tenant_id'], unique=False)
    op.create_table('lookup_hints',
    sa.Column('shop_id', sa.Uuid(), nullable=False),
    sa.Column('signature', sa.String(length=120), nullable=False),
    sa.Column('strategy', sa.String(length=120), nullable=False),
    sa.Column('success_count', sa.Integer(), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], name=op.f('fk_lookup_hints_shop_id_shops'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lookup_hints')),
    sa.UniqueConstraint('shop_id', 'signature', 'strategy', name='uq_lookup_hints_shop_sig_strategy')
    )
    op.create_index(op.f('ix_lookup_hints_shop_id'), 'lookup_hints', ['shop_id'], unique=False)
    op.create_table('import_pages',
    sa.Column('import_id', sa.Uuid(), nullable=False),
    sa.Column('page_number', sa.Integer(), nullable=False),
    sa.Column('image_path', sa.String(length=500), nullable=True),
    sa.Column('status', sa.Enum('pending', 'extracted', 'failed', name='page_status', native_enum=False, length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('extraction', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('model', sa.String(length=64), nullable=True),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('extracted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('candidates', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('match_status', sa.Enum('pending', 'confirmed', 'probable', 'ambiguous', 'not_found', 'continuation', 'no_shop', 'error', name='match_status', native_enum=False, length=20), nullable=False),
    sa.Column('matched_order_id', sa.String(length=64), nullable=True),
    sa.Column('matched_reference', sa.String(length=64), nullable=True),
    sa.Column('match_details', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['import_id'], ['imports.id'], name=op.f('fk_import_pages_import_id_imports'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_import_pages')),
    sa.UniqueConstraint('import_id', 'page_number', name='uq_import_pages_import_page')
    )
    op.create_index(op.f('ix_import_pages_import_id'), 'import_pages', ['import_id'], unique=False)
    op.create_index(op.f('ix_import_pages_matched_order_id'), 'import_pages', ['matched_order_id'], unique=False)
    op.create_table('import_lines',
    sa.Column('page_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('article_ref', sa.String(length=120), nullable=True),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('ean', sa.String(length=32), nullable=True),
    sa.Column('size', sa.String(length=32), nullable=True),
    sa.Column('quantity', sa.Integer(), nullable=True),
    sa.Column('quantity_text', sa.String(length=32), nullable=True),
    sa.Column('returned_quantity_text', sa.String(length=32), nullable=True),
    sa.Column('mark', sa.Enum('R', 'G', 'OK', 'NONE', 'OTHER', name='mark', native_enum=False, length=10), nullable=False),
    sa.Column('mark_text', sa.String(length=64), nullable=True),
    sa.Column('mark_confidence', sa.Float(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['page_id'], ['import_pages.id'], name=op.f('fk_import_lines_page_id_import_pages'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_import_lines'))
    )
    op.create_index(op.f('ix_import_lines_page_id'), 'import_lines', ['page_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_import_lines_page_id'), table_name='import_lines')
    op.drop_table('import_lines')
    op.drop_index(op.f('ix_import_pages_matched_order_id'), table_name='import_pages')
    op.drop_index(op.f('ix_import_pages_import_id'), table_name='import_pages')
    op.drop_table('import_pages')
    op.drop_index(op.f('ix_lookup_hints_shop_id'), table_name='lookup_hints')
    op.drop_table('lookup_hints')
    op.drop_index(op.f('ix_imports_tenant_id'), table_name='imports')
    op.drop_index(op.f('ix_imports_shop_id'), table_name='imports')
    op.drop_index(op.f('ix_imports_file_sha256'), table_name='imports')
    op.drop_table('imports')
