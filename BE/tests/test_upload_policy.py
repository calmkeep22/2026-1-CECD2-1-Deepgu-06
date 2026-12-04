from io import BytesIO

import pytest
from fastapi import UploadFile

from app.core.exceptions import AppException
from app.services.upload_policy import read_validated_upload


def _upload(content: bytes, *, size: int | None = None) -> UploadFile:
    return UploadFile(filename="test.bin", file=BytesIO(content), size=size)


@pytest.mark.asyncio
async def test_read_validated_upload_accepts_mp4_signature():
    content = b"\x00\x00\x00\x18ftypisomvideo"

    assert await read_validated_upload(_upload(content), limit=1024, kind="video") == content


@pytest.mark.asyncio
async def test_read_validated_upload_accepts_image_signatures():
    jpeg = b"\xff\xd8\xff\xe0jpeg"
    png = b"\x89PNG\r\n\x1a\npng"

    assert await read_validated_upload(_upload(jpeg), limit=1024, kind="thumbnail") == jpeg
    assert await read_validated_upload(_upload(png), limit=1024, kind="thumbnail") == png


@pytest.mark.asyncio
async def test_read_validated_upload_rejects_declared_oversize():
    with pytest.raises(AppException) as exc_info:
        await read_validated_upload(_upload(b"\x00\x00\x00\x18ftyp", size=2048), limit=1024, kind="video")

    assert exc_info.value.status_code == 413
    assert exc_info.value.code == "UPLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_read_validated_upload_rejects_actual_oversize_when_size_is_unknown():
    content = b"\x00\x00\x00\x18ftyp" + (b"x" * 20)

    with pytest.raises(AppException) as exc_info:
        await read_validated_upload(_upload(content), limit=16, kind="video")

    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_read_validated_upload_rejects_invalid_signature():
    with pytest.raises(AppException) as exc_info:
        await read_validated_upload(_upload(b"not-an-image"), limit=1024, kind="thumbnail")

    assert exc_info.value.status_code == 415
    assert exc_info.value.code == "UNSUPPORTED_UPLOAD_TYPE"
