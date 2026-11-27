"""Invitación local para habilitar acceso a la ficha del adulto mayor."""
from alembic import op
import sqlalchemy as sa

revision='0025'
down_revision='0024'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('app_preview_invitations',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('patient_id',sa.Uuid(),sa.ForeignKey('app_patients.id'),nullable=False),
        sa.Column('inviter_id',sa.Uuid(),sa.ForeignKey('app_accounts.id'),nullable=False),
        sa.Column('email',sa.String(254),nullable=False),
        sa.Column('token_hash',sa.String(64),nullable=False,unique=True),
        sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('accepted_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('accepted_user_id',sa.Uuid(),sa.ForeignKey('app_accounts.id'),nullable=True),
        sa.Column('revoked_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('delivery_status',sa.String(16),nullable=False),
        sa.Column('payload_encrypted',sa.Text(),nullable=True),
        sa.Column('attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('next_attempt_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()))
    for name in ('patient_id','inviter_id','delivery_status'):
        op.create_index('ix_app_preview_invitations_'+name,'app_preview_invitations',[name])


def downgrade():
    op.drop_table('app_preview_invitations')
