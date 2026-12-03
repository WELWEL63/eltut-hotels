"""add admin notifications

Revision ID: c4f1a2b3d4e5
Revises: manual_quote_pricing
"""

from alembic import op
import sqlalchemy as sa


revision = "c4f1a2b3d4e5"
down_revision = "manual_quote_pricing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admin_notifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column("source_type", sa.String(length=40), nullable=True),
        sa.Column("source_id", sa.String(length=100), nullable=True),
        sa.Column("is_read", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_notifications")),
    )
    op.create_index(op.f("ix_admin_notifications_type"), "admin_notifications", ["type"], unique=False)
    op.create_index(op.f("ix_admin_notifications_is_read"), "admin_notifications", ["is_read"], unique=False)
    op.create_index(
        "ix_admin_notifications_source",
        "admin_notifications",
        ["source_type", "source_id", "type"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_admin_notifications_source", table_name="admin_notifications")
    op.drop_index(op.f("ix_admin_notifications_is_read"), table_name="admin_notifications")
    op.drop_index(op.f("ix_admin_notifications_type"), table_name="admin_notifications")
    op.drop_table("admin_notifications")
