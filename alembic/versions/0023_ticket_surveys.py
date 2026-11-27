"""Encuestas de soporte; conserva tickets y valoraciones históricas."""
from alembic import op
import sqlalchemy as sa

revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('support_ticket_surveys',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('support_tickets.id'), nullable=False, unique=True),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('answered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolution', sa.String(12), nullable=True),
        sa.Column('delivery_status', sa.String(20), nullable=False),
        sa.Column('payload_encrypted', sa.Text(), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("resolution IS NULL OR resolution IN ('yes','partially','no')", name='ck_survey_resolution'))
    op.create_index('ix_support_ticket_surveys_delivery_status', 'support_ticket_surveys', ['delivery_status'])


def downgrade():
    op.drop_table('support_ticket_surveys')
