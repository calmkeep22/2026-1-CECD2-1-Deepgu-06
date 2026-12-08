from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.user import User
from app.utils.response import success_response


router = APIRouter(prefix="/api/audit-logs", tags=["audit"])


@router.get("")
def list_audit_logs(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    action: str | None = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    query = select(AuditLog)
    if action:
        query = query.where(AuditLog.action == action)
    rows = list(
        db.execute(
            query.order_by(desc(AuditLog.id)).offset((page - 1) * size).limit(size)
        ).scalars()
    )
    return success_response(
        {
            "items": [
                {
                    "id": row.id,
                    "actor_user_id": row.actor_user_id,
                    "action": row.action,
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "result": row.result,
                    "ip_address": row.ip_address,
                    "request_id": row.request_id,
                    "detail": row.detail,
                    "created_at": row.created_at,
                }
                for row in rows
            ],
            "page": page,
            "size": size,
        }
    )
