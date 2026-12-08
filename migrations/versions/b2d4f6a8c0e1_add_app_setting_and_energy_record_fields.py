"""add app_setting table and energy_record source/factor/backfilled fields

Revision ID: b2d4f6a8c0e1
Revises: a9c4e7f1b2d3
Create Date: 2026-12-08 09:45:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "b2d4f6a8c0e1"
down_revision = "a9c4e7f1b2d3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_setting",
        sa.Column("setting_id", sa.Integer(), nullable=False),
        sa.Column("emission_factor", sa.Float(), nullable=False),
        sa.Column("factor_source", sa.String(length=150), nullable=False),
        sa.Column("factor_year", sa.Integer(), nullable=False),
        sa.Column("is_placeholder", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("setting_id"),
    )

    with op.batch_alter_table("energy_record", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "source",
                sa.String(length=20),
                nullable=False,
                server_default="estimated",
            )
        )
        batch_op.add_column(
            sa.Column("emission_factor_used", sa.Float(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "backfilled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade():
    with op.batch_alter_table("energy_record", schema=None) as batch_op:
        batch_op.drop_column("backfilled")
        batch_op.drop_column("emission_factor_used")
        batch_op.drop_column("source")

    op.drop_table("app_setting")
