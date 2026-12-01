"""Reseñas locales y referencia desde moderación."""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "caregiver_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("caregiver_id", sa.Uuid(), sa.ForeignKey("marketplace_caregivers.id"), nullable=False),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("app_accounts.id"), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("comment", sa.String(1000), nullable=False),
        sa.Column("hidden", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("caregiver_id", "author_id", name="uq_caregiver_review_author"),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_caregiver_review_rating"),
    )
    op.add_column("moderation_queue", sa.Column("review_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_moderation_review", "moderation_queue", "caregiver_reviews", ["review_id"], ["id"])
    op.create_index("ix_moderation_queue_review_id", "moderation_queue", ["review_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM caregiver_reviews")):
        raise RuntimeError("Existen reseñas vinculadas; el downgrade requiere un plan de conservación.")
    op.drop_index("ix_moderation_queue_review_id", table_name="moderation_queue")
    op.drop_constraint("fk_moderation_review", "moderation_queue", type_="foreignkey")
    op.drop_column("moderation_queue", "review_id")
    op.drop_table("caregiver_reviews")
