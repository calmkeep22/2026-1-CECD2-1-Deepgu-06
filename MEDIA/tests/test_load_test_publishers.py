import importlib.util
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from jose import jwt

from app.core.config import settings


SCRIPT_PATH = Path(__file__).parents[1] / "scripts" / "manage_load_publishers.py"
SPEC = importlib.util.spec_from_file_location("manage_load_publishers", SCRIPT_PATH)
assert SPEC and SPEC.loader
load_publishers = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(load_publishers)


def decode(token: str) -> dict:
    return jwt.decode(
        token,
        settings.media_token_secret,
        algorithms=[settings.media_token_algorithm],
        issuer=settings.media_token_issuer,
        audience=settings.media_token_audience,
    )


def test_read_token_is_scoped_to_one_synthetic_path():
    token = load_publishers._token(
        camera_id="load-test-01",
        stream_key="load-test-01",
        action="read",
        ttl_seconds=600,
    )

    claims = decode(token)

    assert claims["type"] == "media"
    assert claims["actions"] == ["read"]
    assert claims["path"] == f"{settings.mediamtx_rtmp_app}/load-test-01"


def test_publish_command_copies_codec_and_uses_scoped_token():
    command = load_publishers._command(
        camera_id="load-test-01",
        stream_key="load-test-01",
        ttl_seconds=600,
    )

    assert command[command.index("-c") + 1] == "copy"
    token = parse_qs(urlsplit(command[-1]).query)["token"][0]
    claims = decode(token)
    assert claims["type"] == "media-publish"
    assert claims["actions"] == ["publish"]
    assert claims["path"] == f"{settings.mediamtx_rtmp_app}/load-test-01"


@pytest.mark.parametrize("streams", [0, 21])
def test_start_rejects_unsafe_stream_counts(streams):
    with pytest.raises(ValueError, match="between 1 and 20"):
        load_publishers.start(streams=streams, prefix="load-test", ttl_seconds=600)
