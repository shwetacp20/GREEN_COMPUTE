"""simplify lab_closure drop usage_level and idle_fraction

Revision ID: e5a9c2d3f4b5
Revises: d4f8b1c2e3a4
Create Date: 2026-12-30 09:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e5a9c2d3f4b5"
down_revision = "d4f8b1c2e3a4"
branch_labels = None
depends_on = None


def upgrade():
    # Normalize any existing closures to closed behaviour before dropping columns.
    op.execute("UPDATE lab_closure SET usage_level = 'off', idle_fraction = 0.0")
    with op.batch_alter_table("lab_closure", schema=None) as batch_op:
        batch_op.drop_column("usage_level")
        batch_op.drop_column("idle_fraction")


def downgrade():
    with op.batch_alter_table("lab_closure", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("idle_fraction", sa.Float(), nullable=False, server_default="0.3")
        )
        batch_op.add_column(
            sa.Column(
                "usage_level",
                sa.String(length=20),
                nullable=False,
                server_default="off",
            )
        )
