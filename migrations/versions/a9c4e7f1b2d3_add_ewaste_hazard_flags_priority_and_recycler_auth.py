"""add ewaste hazard flags priority and recycler authorized hazards

Revision ID: a9c4e7f1b2d3
Revises: f7b2c3d4e5a6
Create Date: 2026-12-06 21:18:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a9c4e7f1b2d3"
down_revision = "f7b2c3d4e5a6"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("recycler", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "authorized_hazards",
                sa.String(length=255),
                nullable=False,
                server_default="",
            )
        )

    with op.batch_alter_table("disposal_record", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "has_battery",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "crt_display",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "has_lamp",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "damaged_swollen",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "priority",
                sa.String(length=30),
                nullable=False,
                server_default="Normal",
            )
        )


def downgrade():
    with op.batch_alter_table("disposal_record", schema=None) as batch_op:
        batch_op.drop_column("priority")
        batch_op.drop_column("damaged_swollen")
        batch_op.drop_column("has_lamp")
        batch_op.drop_column("crt_display")
        batch_op.drop_column("has_battery")

    with op.batch_alter_table("recycler", schema=None) as batch_op:
        batch_op.drop_column("authorized_hazards")
