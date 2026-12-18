from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.event_notification_outbox import EventNotificationOutbox
from app.models.stream_command_outbox import StreamCommandOutbox
from app.models.user import User
from app.utils.response import success_response


router = APIRouter(prefix="/api/ops", tags=["operations"])


@router.get("/summary")
def operations_summary(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    status_counts = dict(
        db.execute(
            select(StreamCommandOutbox.status, func.count(StreamCommandOutbox.id)).group_by(
                StreamCommandOutbox.status
            )
        ).all()
    )
    oldest_pending = db.execute(
        select(func.min(StreamCommandOutbox.created_at)).where(
            StreamCommandOutbox.status.in_(("PENDING", "FAILED", "PROCESSING"))
        )
    ).scalar_one_or_none()
    event_notification_counts = dict(
        db.execute(
            select(
                EventNotificationOutbox.status,
                func.count(EventNotificationOutbox.id),
            ).group_by(EventNotificationOutbox.status)
        ).all()
    )
    oldest_event_notification = db.execute(
        select(func.min(EventNotificationOutbox.created_at)).where(
            EventNotificationOutbox.status.in_(("PENDING", "FAILED", "PROCESSING"))
        )
    ).scalar_one_or_none()
    failed_logins = db.execute(
        select(func.count(AuditLog.id)).where(
            AuditLog.action == "AUTH_LOGIN",
            AuditLog.result == "FAILED",
            AuditLog.created_at >= datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=15),
        )
    ).scalar_one()
    return success_response(
        {
            "stream_commands": status_counts,
            "oldest_pending_at": oldest_pending,
            "event_notifications": event_notification_counts,
            "oldest_event_notification_at": oldest_event_notification,
            "failed_logins_last_15m": failed_logins,
        }
    )
