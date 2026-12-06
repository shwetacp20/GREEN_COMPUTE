"""add asset specs and image_filename

Revision ID: f7b2c3d4e5a6
Revises: e4c1a8b29f01
Create Date: 2026-12-06 20:42:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f7b2c3d4e5a6"
down_revision = "e4c1a8b29f01"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.add_column(sa.Column("host_name", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("os", sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column("processor", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("ram_gb", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("storage", sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column("image_filename", sa.String(length=255), nullable=True))


def downgrade():
    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.drop_column("image_filename")
        batch_op.drop_column("storage")
        batch_op.drop_column("ram_gb")
        batch_op.drop_column("processor")
        batch_op.drop_column("os")
        batch_op.drop_column("host_name")
