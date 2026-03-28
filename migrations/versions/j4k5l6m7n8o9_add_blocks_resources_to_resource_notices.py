"""add_blocks_resources_to_resource_notices

Revision ID: j4k5l6m7n8o9
Revises: i3j4k5l6m7n8
Create Date: 2026-03-26 15:00:00.000000

Mudanças:
  - Nova coluna sistur_resource_notices.blocks_resources (Boolean, default False)
  - Nova coluna sistur_resource_notices.blocked_resource_ids (JSON nullable)
"""
from alembic import op
import sqlalchemy as sa


revision = 'j4k5l6m7n8o9'
down_revision = 'i3j4k5l6m7n8'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'sistur_resource_notices',
        sa.Column('blocks_resources', sa.Boolean(), nullable=False, server_default=sa.text('0')),
    )
    op.add_column(
        'sistur_resource_notices',
        sa.Column('blocked_resource_ids', sa.JSON(), nullable=True),
    )


def downgrade():
    op.drop_column('sistur_resource_notices', 'blocked_resource_ids')
    op.drop_column('sistur_resource_notices', 'blocks_resources')
