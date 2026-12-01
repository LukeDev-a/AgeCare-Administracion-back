"""Postulación y revisión manual de certificados; conserva perfiles existentes."""
from alembic import op
import sqlalchemy as sa
revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('marketplace_caregivers',sa.Column('app_account_id',sa.Uuid(),nullable=True))
    op.add_column('marketplace_caregivers',sa.Column('application_hash',sa.String(64),nullable=True))
    op.create_foreign_key('fk_caregiver_app_account','marketplace_caregivers','app_accounts',['app_account_id'],['id'])
    op.create_unique_constraint('uq_caregiver_app_account','marketplace_caregivers',['app_account_id'])
    op.create_table('caregiver_certificates',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('caregiver_id',sa.Uuid(),sa.ForeignKey('marketplace_caregivers.id'),nullable=False),
        sa.Column('filename',sa.String(120),nullable=False),
        sa.Column('media_type',sa.String(40),nullable=False),
        sa.Column('size_bytes',sa.Integer(),nullable=False),
        sa.Column('file_encrypted',sa.Text(),nullable=False),
        sa.Column('verified',sa.Boolean(),nullable=False,server_default=sa.false()),
        sa.Column('version',sa.Integer(),nullable=False,server_default='1'),
        sa.Column('verified_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('verified_by_name',sa.String(120),nullable=True),
        sa.Column('review_note',sa.String(500),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.func.now()))
    op.create_index('ix_caregiver_certificates_caregiver_id','caregiver_certificates',['caregiver_id'])

def downgrade():
    op.drop_table('caregiver_certificates')
    op.drop_constraint('uq_caregiver_app_account','marketplace_caregivers',type_='unique')
    op.drop_constraint('fk_caregiver_app_account','marketplace_caregivers',type_='foreignkey')
    op.drop_column('marketplace_caregivers','application_hash')
    op.drop_column('marketplace_caregivers','app_account_id')
