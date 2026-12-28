"""montee en charge : totaux des bons, recherche indexee, file d'attente, limites d'essais

Revision ID: a3f0c8d41b77
Revises: 7c1e5d2a9f40
Create Date: 2026-12-29
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'a3f0c8d41b77'
down_revision: str | None = '7c1e5d2a9f40'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOTALS = ('pages_read', 'pages_failed', 'found_count', 'check_count', 'order_count', 'ready_count', 'review_count',
          'approved_count', 'applied_count', 'issue_count', 'total_count', 'partial_count', 'kept_count', 'unsure_count')
WHEN = sa.DateTime(timezone=True)

# (table, index, colonne) : couverts par les nouveaux index, ou par une contrainte d'unicité.
REPLACED = (
    ('imports', 'ix_imports_tenant_id', 'tenant_id'),
    ('imports', 'ix_imports_file_sha256', 'file_sha256'),
    ('import_pages', 'ix_import_pages_import_id', 'import_id'),
    ('import_orders', 'ix_import_orders_import_id', 'import_id'),
    ('credit_movements', 'ix_credit_movements_tenant_id', 'tenant_id'),
    ('credit_movements', 'ix_credit_movements_import_id', 'import_id'),
    ('credit_movements', 'ix_credit_movements_created_at', 'created_at'),
    ('audit_logs', 'ix_audit_logs_tenant_id', 'tenant_id'),
)


def upgrade() -> None:
    op.execute("SET LOCAL statement_timeout = 0")
    op.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')

    op.add_column('users', sa.Column('token_version', sa.Integer(), server_default='0', nullable=False))

    # --- Bons : file d'attente et totaux
    op.add_column('imports', sa.Column('queued_at', WHEN, server_default=sa.func.now(), nullable=False))
    op.add_column('imports', sa.Column('busy_until', WHEN, nullable=True))
    op.add_column('imports', sa.Column('attempts', sa.Integer(), server_default='0', nullable=False))
    for name in TOTALS:
        op.add_column('imports', sa.Column(name, sa.Integer(), server_default='0', nullable=False))
    op.execute("""
        UPDATE imports i SET
            queued_at = i.created_at,
            pages_read = coalesce(p.done, 0), pages_failed = coalesce(p.failed, 0),
            found_count = coalesce(p.found, 0), check_count = coalesce(p.to_check, 0),
            order_count = coalesce(o.n, 0), ready_count = coalesce(o.ready, 0), review_count = coalesce(o.review, 0),
            approved_count = coalesce(o.approved, 0), applied_count = coalesce(o.applied, 0),
            issue_count = coalesce(o.issue, 0), total_count = coalesce(o.total, 0),
            partial_count = coalesce(o.partial, 0), kept_count = coalesce(o.kept, 0),
            unsure_count = coalesce(o.unsure, 0),
            updated_at = greatest(i.updated_at, o.last_applied)
        FROM imports src
        LEFT JOIN (
            SELECT import_id,
                count(*) FILTER (WHERE status = 'extracted') AS done,
                count(*) FILTER (WHERE status = 'failed') AS failed,
                count(*) FILTER (WHERE match_status IN ('confirmed', 'continuation')) AS found,
                count(*) FILTER (WHERE match_status IN ('probable', 'ambiguous', 'not_found', 'error')) AS to_check
            FROM import_pages GROUP BY import_id
        ) p ON p.import_id = src.id
        LEFT JOIN (
            SELECT import_id, count(*) AS n, max(applied_at) AS last_applied,
                count(*) FILTER (WHERE state = 'ready') AS ready,
                count(*) FILTER (WHERE state = 'to_review') AS review,
                count(*) FILTER (WHERE state = 'approved') AS approved,
                count(*) FILTER (WHERE state = 'applied') AS applied,
                count(*) FILTER (WHERE state <> 'applied' AND apply_result IN ('failed', 'state_changed')) AS issue,
                count(*) FILTER (WHERE coalesce(forced_outcome, outcome) = 'total') AS total,
                count(*) FILTER (WHERE coalesce(forced_outcome, outcome) = 'partial') AS partial,
                count(*) FILTER (WHERE coalesce(forced_outcome, outcome) = 'none') AS kept,
                count(*) FILTER (WHERE coalesce(forced_outcome, outcome) = 'undetermined') AS unsure
            FROM import_orders GROUP BY import_id
        ) o ON o.import_id = src.id
        WHERE src.id = i.id
    """)

    # --- Numéros recherchés
    op.create_table(
        'import_numbers',
        sa.Column('page_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.String(length=4), nullable=False),
        sa.Column('number', sa.String(length=64), nullable=False),
        sa.Column('import_id', sa.Uuid(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['page_id'], ['import_pages.id'], ondelete='CASCADE',
                                name=op.f('fk_import_numbers_page_id_import_pages')),
        sa.ForeignKeyConstraint(['import_id'], ['imports.id'], ondelete='CASCADE',
                                name=op.f('fk_import_numbers_import_id_imports')),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE',
                                name=op.f('fk_import_numbers_tenant_id_tenants')),
        sa.PrimaryKeyConstraint('page_id', 'kind', 'number', name=op.f('pk_import_numbers')),
    )
    op.execute(r"""
        INSERT INTO import_numbers (page_id, kind, number, import_id, tenant_id)
        SELECT DISTINCT n.page_id, n.kind, n.number, n.import_id, i.tenant_id
        FROM (
            SELECT p.id AS page_id, p.import_id, v.kind,
                   left(upper(regexp_replace(v.number, '\s', '', 'g')), 64) AS number
            FROM import_pages p
            CROSS JOIN LATERAL (
                SELECT 'id' AS kind, p.matched_order_id::text AS number
                UNION ALL SELECT 'ref', p.matched_reference::text
                UNION ALL SELECT 'read', c.item ->> 'value'
                FROM jsonb_array_elements(
                    CASE WHEN jsonb_typeof(p.candidates) = 'array' THEN p.candidates ELSE '[]'::jsonb END
                ) AS c(item)
            ) v
        ) n
        JOIN imports i ON i.id = n.import_id
        WHERE n.number <> ''
    """)

    # --- Journal : bon, boutique et commandes concernés
    op.add_column('audit_logs', sa.Column('import_id', sa.Uuid(), nullable=True))
    op.add_column('audit_logs', sa.Column('filename', sa.String(length=255), nullable=True))
    op.add_column('audit_logs', sa.Column('shop_id', sa.Uuid(), nullable=True))
    op.add_column('audit_logs', sa.Column('numbers', sa.Text(), nullable=True))
    uuid_like = r"'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
    op.execute(f"UPDATE audit_logs SET import_id = entity_id::uuid "
               f"WHERE entity_type = 'import' AND entity_id ~ {uuid_like}")
    op.execute("ANALYZE audit_logs")  # sans statistiques, la suite serait très lente sur un gros journal
    op.execute("ANALYZE imports")
    # Nom et boutique : ceux du bon, sinon (bon supprimé) ceux notés au dépôt.
    op.execute(f"""
        UPDATE audit_logs a SET
            filename = left(coalesce(i.filename, noted.filename, a.data ->> 'filename'), 255),
            shop_id = CASE WHEN i.id IS NOT NULL THEN i.shop_id
                           WHEN noted.shop ~ {uuid_like} THEN noted.shop::uuid END
        FROM (SELECT DISTINCT import_id FROM audit_logs WHERE import_id IS NOT NULL) src
        LEFT JOIN imports i ON i.id = src.import_id
        LEFT JOIN (
            SELECT DISTINCT ON (import_id) import_id, data ->> 'filename' AS filename,
                   coalesce(data ->> 'import_shop_id', data ->> 'shop_id') AS shop
            FROM audit_logs
            WHERE entity_type = 'import' AND import_id IS NOT NULL
              AND (action = 'import.created' OR data ? 'import_shop_id')
            ORDER BY import_id, (action = 'import.created') DESC
        ) noted ON noted.import_id = src.import_id
        WHERE src.import_id = a.import_id
    """)
    op.execute("""
        UPDATE audit_logs a SET numbers = '|' || n.found || '|'
        FROM (
            SELECT l.id, string_agg(DISTINCT v.number, '|') AS found
            FROM audit_logs l
            CROSS JOIN LATERAL (
                SELECT '#' || (l.data ->> 'order_id') AS number
                UNION ALL SELECT upper(l.data ->> 'reference')
                UNION ALL SELECT '#' || (o.item ->> 'order_id') FROM jsonb_array_elements(
                    CASE WHEN jsonb_typeof(l.data -> 'orders') = 'array' THEN l.data -> 'orders' ELSE '[]' END) o(item)
                UNION ALL SELECT upper(o.item ->> 'reference') FROM jsonb_array_elements(
                    CASE WHEN jsonb_typeof(l.data -> 'orders') = 'array' THEN l.data -> 'orders' ELSE '[]' END) o(item)
            ) v
            WHERE l.entity_type = 'import' AND v.number <> ''
            GROUP BY l.id
        ) n WHERE n.id = a.id
    """)

    # --- Limites d'essais : données jetables, sans journal PostgreSQL
    op.create_table(
        'rate_limits',
        sa.Column('key', sa.String(length=200), nullable=False),
        sa.Column('count', sa.Integer(), nullable=False),
        sa.Column('expires_at', WHEN, nullable=False),
        sa.PrimaryKeyConstraint('key', name=op.f('pk_rate_limits')),
        prefixes=['UNLOGGED'],
    )
    op.create_index(op.f('ix_rate_limits_expires_at'), 'rate_limits', ['expires_at'])

    # --- Index, après les mises à jour (plus rapide)
    newest = sa.text('created_at DESC')
    trgm = 'gin_trgm_ops'
    waiting = sa.text("status IN ('queued', 'processing')")
    of_import = sa.text("entity_type = 'import'")
    op.create_index('ix_imports_tenant_created', 'imports', ['tenant_id', newest, 'id'])
    op.create_index('ix_imports_tenant_name', 'imports', ['tenant_id', sa.text('lower(filename)')])
    op.create_index('ix_imports_tenant_person', 'imports', ['tenant_id', 'created_by'])
    op.create_index('ix_imports_tenant_sha256', 'imports', ['tenant_id', 'file_sha256'])
    op.create_index('ix_imports_tenant_updated', 'imports', ['tenant_id', 'updated_at'],
                    postgresql_where=sa.text('applied_count > 0'))
    op.create_index('ix_imports_queue', 'imports', ['queued_at'], postgresql_where=waiting)
    op.create_index('ix_imports_filename_trgm', 'imports', ['filename'], postgresql_using='gin',
                    postgresql_ops={'filename': trgm})
    op.create_index(op.f('ix_import_numbers_import_id'), 'import_numbers', ['import_id'])
    op.create_index('ix_import_numbers_search', 'import_numbers', ['tenant_id', 'number'],
                    postgresql_include=['kind', 'import_id'], postgresql_ops={'number': 'varchar_pattern_ops'})
    op.create_index('ix_audit_logs_import_history', 'audit_logs', ['tenant_id', newest, 'id'],
                    postgresql_include=['action', 'shop_id', 'user_id'], postgresql_where=of_import)
    op.create_index('ix_audit_logs_import_people', 'audit_logs', ['tenant_id', 'user_id'], postgresql_where=of_import)
    op.create_index('ix_audit_logs_import_id', 'audit_logs', ['import_id'])
    op.create_index('ix_audit_logs_filename_trgm', 'audit_logs', ['filename'], postgresql_using='gin',
                    postgresql_ops={'filename': trgm})
    op.create_index('ix_audit_logs_numbers_trgm', 'audit_logs', ['numbers'], postgresql_using='gin',
                    postgresql_ops={'numbers': trgm})
    op.create_index('ix_credit_buckets_usable', 'credit_buckets', ['tenant_id', 'expires_at'],
                    postgresql_where=sa.text('remaining > 0'))
    op.create_index('ix_credit_movements_tenant_created', 'credit_movements', ['tenant_id', newest],
                    postgresql_include=['kind', 'amount'])
    op.create_index('ix_credit_movements_import_page', 'credit_movements', ['import_id', 'page_number'])
    op.create_index('ix_credit_movements_month', 'credit_movements', ['created_at'],
                    postgresql_include=['kind', 'amount'])
    for table, index, _ in REPLACED:
        op.drop_index(index, table_name=table)


def downgrade() -> None:
    for table, index, column in REPLACED:
        op.create_index(index, table, [column])
    for table, names in {
        'imports': ('tenant_created', 'tenant_name', 'tenant_person', 'tenant_sha256', 'tenant_updated', 'queue',
                    'filename_trgm'),
        'audit_logs': ('import_history', 'import_people', 'import_id', 'filename_trgm', 'numbers_trgm'),
        'credit_buckets': ('usable',),
        'credit_movements': ('tenant_created', 'import_page', 'month'),
    }.items():
        for name in names:
            op.drop_index(f'ix_{table}_{name}', table_name=table)
    op.drop_table('rate_limits')
    op.drop_table('import_numbers')
    for name in ('numbers', 'shop_id', 'filename', 'import_id'):
        op.drop_column('audit_logs', name)
    for name in (*TOTALS, 'attempts', 'busy_until', 'queued_at'):
        op.drop_column('imports', name)
    op.drop_column('users', 'token_version')
