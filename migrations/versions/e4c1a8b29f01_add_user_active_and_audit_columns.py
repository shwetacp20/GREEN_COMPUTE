"""add user active flag and audit columns

Revision ID: e4c1a8b29f01
Revises: bd8ad5896450
Create Date: 2026-12-02 19:54:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e4c1a8b29f01"
down_revision = "bd8ad5896450"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("user", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )

    op.execute("UPDATE user SET role = 'admin' WHERE role = 'Admin'")
    op.execute("UPDATE user SET role = 'lab_assistant' WHERE role = 'LabStaff'")

    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("updated_by", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_asset_created_by_user", "user", ["created_by"], ["user_id"]
        )
        batch_op.create_foreign_key(
            "fk_asset_updated_by_user", "user", ["updated_by"], ["user_id"]
        )

    with op.batch_alter_table("maintenance", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("updated_by", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_maintenance_created_by_user", "user", ["created_by"], ["user_id"]
        )
        batch_op.create_foreign_key(
            "fk_maintenance_updated_by_user", "user", ["updated_by"], ["user_id"]
        )

    with op.batch_alter_table("disposal_record", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("updated_by", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_disposal_record_created_by_user", "user", ["created_by"], ["user_id"]
        )
        batch_op.create_foreign_key(
            "fk_disposal_record_updated_by_user", "user", ["updated_by"], ["user_id"]
        )


def downgrade():
    with op.batch_alter_table("disposal_record", schema=None) as batch_op:
        batch_op.drop_constraint(
            "fk_disposal_record_updated_by_user", type_="foreignkey"
        )
        batch_op.drop_constraint(
            "fk_disposal_record_created_by_user", type_="foreignkey"
        )
        batch_op.drop_column("updated_by")
        batch_op.drop_column("created_by")

    with op.batch_alter_table("maintenance", schema=None) as batch_op:
        batch_op.drop_constraint("fk_maintenance_updated_by_user", type_="foreignkey")
        batch_op.drop_constraint("fk_maintenance_created_by_user", type_="foreignkey")
        batch_op.drop_column("updated_by")
        batch_op.drop_column("created_by")

    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.drop_constraint("fk_asset_updated_by_user", type_="foreignkey")
        batch_op.drop_constraint("fk_asset_created_by_user", type_="foreignkey")
        batch_op.drop_column("updated_by")
        batch_op.drop_column("created_by")

    with op.batch_alter_table("user", schema=None) as batch_op:
        batch_op.drop_column("active")
