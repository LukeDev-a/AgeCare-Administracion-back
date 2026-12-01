"""Perfiles médicos reutilizando documentos y solicitudes profesionales existentes."""
from alembic import op
import sqlalchemy as sa
revision='0028'
down_revision='0027'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('marketplace_caregivers',sa.Column('profession',sa.String(12),nullable=False,server_default='caregiver'))
    op.add_column('marketplace_caregivers',sa.Column('registration_number',sa.String(60),nullable=True))
    op.add_column('marketplace_caregivers',sa.Column('version',sa.Integer(),nullable=False,server_default='1'))
    op.create_check_constraint('ck_professional_kind','marketplace_caregivers',"profession IN ('caregiver','doctor')")
    op.create_unique_constraint('uq_professional_registration','marketplace_caregivers',['registration_number'])

def downgrade():
    # No convertir médicos existentes en cuidadoras ni perder su habilitación silenciosamente.
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM marketplace_caregivers WHERE profession='doctor'")):
        raise RuntimeError('Existen perfiles médicos; el downgrade requiere un plan de conservación explícito.')
    op.drop_constraint('uq_professional_registration','marketplace_caregivers',type_='unique')
    op.drop_constraint('ck_professional_kind','marketplace_caregivers',type_='check')
    for column in ('version','registration_number','profession'):op.drop_column('marketplace_caregivers',column)
