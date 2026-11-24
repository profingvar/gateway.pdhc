"""#1054: cdr_delivery_log.source_observation_id — stable Observation.id.

uuid5 of (provider org, the provider's result_id); NULL when the provider sent
no result_id. Nullable, no backfill: no provider has sent a result_id before
#1054, so every existing row is NULL by definition. Indexed: the ingestion
transition check and the forwarder's ordering hold query on it.

Revision ID: d4e6f8a0b2c5
Revises: c3d5e7f9a1b4
Create Date: 2026-11-24
"""
from alembic import op
import sqlalchemy as sa

revision = 'd4e6f8a0b2c5'
down_revision = 'c3d5e7f9a1b4'
branch_labels = None
depends_on = None

COL = 'source_observation_id'
IDX = 'ix_cdr_delivery_log_source_observation_id'


def upgrade():
    insp = sa.inspect(op.get_bind())
    if COL not in {c['name'] for c in insp.get_columns('cdr_delivery_log')}:
        op.add_column('cdr_delivery_log',
                      sa.Column(COL, sa.String(length=36), nullable=True))
    if IDX not in {i['name'] for i in insp.get_indexes('cdr_delivery_log')}:
        op.create_index(IDX, 'cdr_delivery_log', [COL])


def downgrade():
    insp = sa.inspect(op.get_bind())
    if IDX in {i['name'] for i in insp.get_indexes('cdr_delivery_log')}:
        op.drop_index(IDX, table_name='cdr_delivery_log')
    if COL in {c['name'] for c in insp.get_columns('cdr_delivery_log')}:
        op.drop_column('cdr_delivery_log', COL)
