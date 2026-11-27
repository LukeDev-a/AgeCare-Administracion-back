"""Acceso local de presentación vinculado al directorio existente."""
from alembic import op
import sqlalchemy as sa

revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('app_preview_access',
        sa.Column('user_id',sa.Uuid(),sa.ForeignKey('app_accounts.id'),primary_key=True),
        sa.Column('password_hash',sa.String(255),nullable=False),
        sa.Column('session_hash',sa.String(64),nullable=True,unique=True),
        sa.Column('expires_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('failed_attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('locked_until',sa.DateTime(timezone=True),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()))


def downgrade():
    op.drop_table('app_preview_access')
