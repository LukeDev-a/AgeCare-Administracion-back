"""Origen de mensajes y envío explícito por correo; conserva conversaciones anteriores."""
from alembic import op
import sqlalchemy as sa
revision='0029'
down_revision='0028'
branch_labels=None
depends_on=None

def upgrade():
    for column in (
        sa.Column('source',sa.String(12),nullable=False,server_default='legacy'),
        sa.Column('recorded_by_name',sa.String(120),nullable=True),
        sa.Column('mail_delivery_status',sa.String(24),nullable=False,server_default='not_requested'),
        sa.Column('mail_payload_encrypted',sa.Text(),nullable=True),
        sa.Column('mail_attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('mail_message_id',sa.String(254),nullable=True),
        sa.Column('mail_attempted_at',sa.DateTime(timezone=True),nullable=True),
    ):op.add_column('support_ticket_replies',column)

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM support_ticket_replies WHERE mail_delivery_status!='not_requested' OR source='email'")):
        raise RuntimeError('Existen mensajes con correo/origen registrado; el downgrade requiere un plan de conservación.')
    for name in ('mail_attempted_at','mail_message_id','mail_attempts','mail_payload_encrypted','mail_delivery_status','recorded_by_name','source'):
        op.drop_column('support_ticket_replies',name)
