"""Add versioned stream commands and a transactional outbox.

Revision ID: 20261208_0003
Revises: 20261127_0002
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261208_0003"
down_revision: Union[str, Sequence[str], None] = "20261127_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "cameras",
        sa.Column("desired_status", sa.String(length=20), nullable=False, server_default="STOPPED"),
    )
    op.add_column(
        "cameras",
        sa.Column("operation_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        "UPDATE cameras SET desired_status = "
        "CASE WHEN status IN ('STARTING', 'RUNNING') THEN 'RUNNING' ELSE 'STOPPED' END"
    )
    op.alter_column("cameras", "desired_status", server_default=None)
    op.alter_column("cameras", "operation_version", server_default=None)

    op.create_table(
        "stream_command_outbox",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("operation_id", sa.String(length=36), nullable=False),
        sa.Column("camera_id", sa.BigInteger(), nullable=False),
        sa.Column("operation_version", sa.Integer(), nullable=False),
        sa.Column("command_type", sa.String(length=10), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(), nullable=False),
        sa.Column("locked_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("operation_id"),
    )
    op.create_index(
        "ix_stream_command_outbox_camera_id",
        "stream_command_outbox",
        ["camera_id"],
        unique=False,
    )
    op.create_index(
        "ix_stream_command_outbox_status",
        "stream_command_outbox",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_stream_command_outbox_status", table_name="stream_command_outbox")
    op.drop_index("ix_stream_command_outbox_camera_id", table_name="stream_command_outbox")
    op.drop_table("stream_command_outbox")
    op.drop_column("cameras", "operation_version")
    op.drop_column("cameras", "desired_status")
