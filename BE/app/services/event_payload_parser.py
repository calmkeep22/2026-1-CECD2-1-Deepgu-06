import json
import math
from dataclasses import dataclass
from datetime import datetime

from app.core.exceptions import AppException
from app.schemas.event import EventCreateRequest


@dataclass(frozen=True)
class EventIngestionCommand:
    index: int
    ai_event_id: str
    payload: EventCreateRequest
    ended_at: datetime | None
    duration_sec: float | None
    source: dict


def _invalid_event(index: int, message: str) -> AppException:
    return AppException(status_code=400, code="INVALID_EVENT", message=f"event[{index}] {message}")


def _parse_datetime(value: object, *, index: int, field: str, required: bool) -> datetime | None:
    if value in (None, ""):
        if required:
            raise _invalid_event(index, f"is missing {field}")
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise _invalid_event(index, f"has invalid {field}") from exc


def _parse_number(value: object, *, index: int, field: str, default: float = 0.0) -> float:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise _invalid_event(index, f"has invalid {field}")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise _invalid_event(index, f"has invalid {field}") from exc
    if not math.isfinite(parsed):
        raise _invalid_event(index, f"has invalid {field}")
    return parsed


def parse_event_payload(raw_payload: str | bytes, *, fallback_camera_id: str = "") -> list[EventIngestionCommand]:
    try:
        payload = json.loads(raw_payload)
    except (json.JSONDecodeError, TypeError) as exc:
        raise AppException(400, "INVALID_PAYLOAD", "payload must be valid JSON") from exc

    if not isinstance(payload, dict):
        raise AppException(400, "INVALID_PAYLOAD", "payload must be a JSON object")

    events = payload.get("events", [])
    if not isinstance(events, list):
        raise AppException(400, "INVALID_PAYLOAD", "events must be a list")

    commands = []
    for index, event_data in enumerate(events):
        if not isinstance(event_data, dict):
            raise _invalid_event(index, "must be an object")

        ai_event_id = str(event_data.get("event_id") or "").strip()
        if not ai_event_id:
            raise AppException(400, "AI_EVENT_ID_REQUIRED", f"event[{index}] is missing event_id")
        if len(ai_event_id) > 120:
            raise AppException(400, "AI_EVENT_ID_TOO_LONG", f"event[{index}] event_id exceeds 120 characters")

        detected_at = _parse_datetime(
            event_data.get("started_at") or payload.get("generated_at"),
            index=index,
            field="started_at/generated_at",
            required=True,
        )
        ended_at = _parse_datetime(
            event_data.get("ended_at"), index=index, field="ended_at", required=False
        )
        camera_id = str(
            event_data.get("stream_id")
            or payload.get("stream_id")
            or fallback_camera_id
            or payload.get("cctv_id")
            or ""
        ).strip()
        if not camera_id:
            raise _invalid_event(index, "is missing camera identifier")

        confidence = _parse_number(event_data.get("confidence"), index=index, field="confidence")
        duration = _parse_number(event_data.get("duration_sec"), index=index, field="duration_sec")
        commands.append(
            EventIngestionCommand(
                index=index,
                ai_event_id=ai_event_id,
                payload=EventCreateRequest(
                    camera_id=camera_id,
                    detected_at=detected_at,
                    anomaly_type=str(event_data.get("label") or "fight"),
                    confidence=confidence,
                    description=event_data.get("description"),
                ),
                ended_at=ended_at,
                duration_sec=duration or None,
                source=event_data,
            )
        )
    return commands
