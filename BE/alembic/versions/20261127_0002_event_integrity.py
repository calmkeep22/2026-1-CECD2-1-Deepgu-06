"""Add event-to-camera integrity and AI event idempotency.

Revision ID: 20261127_0002
Revises: 20261026_0001
Create Date: 2026-11-27

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261127_0002"
down_revision: Union[str, Sequence[str], None] = "20261026_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    orphan = bind.execute(
        sa.text(
            """
            SELECT e.camera_id
            FROM events AS e
            LEFT JOIN cameras AS c ON c.camera_id = e.camera_id
            WHERE c.id IS NULL
            LIMIT 1
            """
        )
    ).first()
    if orphan is not None:
        raise RuntimeError(
            "Cannot add events camera foreign key: orphan events exist "
            f"for camera_id={orphan[0]!r}. Register or clean those events first."
        )

    duplicate = bind.execute(
        sa.text(
            """
            SELECT camera_id, ai_event_id, COUNT(*) AS duplicate_count
            FROM events
            WHERE ai_event_id IS NOT NULL
            GROUP BY camera_id, ai_event_id
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot add AI event uniqueness constraint: duplicate events exist "
            f"for camera_id={duplicate[0]!r}, ai_event_id={duplicate[1]!r}."
        )

    op.create_foreign_key(
        "fk_events_camera_id_cameras",
        "events",
        "cameras",
        ["camera_id"],
        ["camera_id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_events_camera_ai_event",
        "events",
        ["camera_id", "ai_event_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_events_camera_ai_event", "events", type_="unique")
    op.drop_constraint("fk_events_camera_id_cameras", "events", type_="foreignkey")
