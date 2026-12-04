import json

import pytest

from app.core.exceptions import AppException
from app.services.event_payload_parser import parse_event_payload


def test_parse_event_payload_normalizes_command():
    commands = parse_event_payload(
        json.dumps(
            {
                "stream_id": "camera-01",
                "generated_at": "2026-12-04T12:00:00",
                "events": [
                    {
                        "event_id": "ai-event-01",
                        "label": "fall",
                        "confidence": "0.95",
                        "duration_sec": "2.5",
                        "ended_at": "2026-12-04T12:00:02.500000",
                    }
                ],
            }
        )
    )

    command = commands[0]
    assert command.ai_event_id == "ai-event-01"
    assert command.payload.camera_id == "camera-01"
    assert command.payload.anomaly_type == "fall"
    assert command.payload.confidence == pytest.approx(0.95)
    assert command.duration_sec == pytest.approx(2.5)
    assert command.ended_at is not None


@pytest.mark.parametrize(
    ("event", "expected_code"),
    [
        ({"confidence": 0.9}, "AI_EVENT_ID_REQUIRED"),
        ({"event_id": "x" * 121}, "AI_EVENT_ID_TOO_LONG"),
        ({"event_id": "event-01", "confidence": "NaN"}, "INVALID_EVENT"),
    ],
)
def test_parse_event_payload_rejects_invalid_event(event, expected_code):
    with pytest.raises(AppException) as exc_info:
        parse_event_payload(
            json.dumps(
                {
                    "stream_id": "camera-01",
                    "generated_at": "2026-12-04T12:00:00",
                    "events": [event],
                }
            )
        )

    assert exc_info.value.code == expected_code


def test_parse_event_payload_rejects_non_object_event():
    with pytest.raises(AppException) as exc_info:
        parse_event_payload(
            json.dumps(
                {
                    "stream_id": "camera-01",
                    "generated_at": "2026-12-04T12:00:00",
                    "events": ["invalid"],
                }
            )
        )

    assert exc_info.value.code == "INVALID_EVENT"
