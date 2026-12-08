import json
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.request_context import client_ip_context, request_id_context
from app.models.audit_log import AuditLog


def add_audit_log(
    db: Session,
    *,
    action: str,
    result: str,
    actor_user_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    detail: dict | None = None,
) -> AuditLog:
    row = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        result=result,
        ip_address=client_ip_context.get(),
        request_id=request_id_context.get(),
        detail=json.dumps(detail, ensure_ascii=False, separators=(",", ":")) if detail else None,
        created_at=datetime.now(UTC).replace(tzinfo=None),
    )
    db.add(row)
    return row
