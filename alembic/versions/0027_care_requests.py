"""Solicitudes de cuidado aceptadas antes de vincular cuentas; sin alterar datos previos."""
from alembic import op
import sqlalchemy as sa
revision='0027'
down_revision='0026'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('care_requests',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('patient_id',sa.Uuid(),sa.ForeignKey('app_patients.id'),nullable=False),
        sa.Column('caregiver_id',sa.Uuid(),sa.ForeignKey('marketplace_caregivers.id'),nullable=False),
        sa.Column('requester_id',sa.Uuid(),sa.ForeignKey('app_accounts.id'),nullable=False),
        sa.Column('message',sa.String(1000),nullable=False),
        sa.Column('status',sa.String(12),nullable=False,server_default='pending'),
        sa.Column('version',sa.Integer(),nullable=False,server_default='1'),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()),
        sa.Column('decided_at',sa.DateTime(timezone=True),nullable=True),
        sa.CheckConstraint("status IN ('pending','accepted','rejected')",name='ck_care_request_status'))
    for column in ('patient_id','caregiver_id','requester_id'):
        op.create_index('ix_care_requests_'+column,'care_requests',[column])

def downgrade():
    op.drop_table('care_requests')
