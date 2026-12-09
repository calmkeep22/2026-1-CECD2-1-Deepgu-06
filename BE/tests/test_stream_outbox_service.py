from types import SimpleNamespace
from unittest.mock import MagicMock

from app.core.enums import StreamCommandStatus, StreamCommandType
from app.services.stream_outbox_service import add_stream_command


def test_add_stream_command_persists_typed_contract_values():
    db = MagicMock()
    camera = SimpleNamespace(id=100)

    command = add_stream_command(
        db,
        camera=camera,
        command_type=StreamCommandType.START,
        operation_id="operation-01",
        operation_version=3,
        payload={"stream_key": "stream-01"},
    )

    assert command.command_type == StreamCommandType.START.value
    assert command.status == StreamCommandStatus.PENDING.value
    assert command.operation_version == 3
    db.add.assert_called_once_with(command)
