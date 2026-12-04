from typing import Literal

from fastapi import UploadFile

from app.core.exceptions import AppException


UploadKind = Literal["video", "thumbnail"]


def _has_expected_signature(header: bytes, kind: UploadKind) -> bool:
    if kind == "video":
        return b"ftyp" in header
    return header.startswith(b"\xff\xd8\xff") or header.startswith(b"\x89PNG\r\n\x1a\n")


async def read_validated_upload(upload: UploadFile, *, limit: int, kind: UploadKind) -> bytes:
    """Read an upload only after checking its declared size and file signature."""
    if upload.size is not None and upload.size > limit:
        raise AppException(
            status_code=413,
            code="UPLOAD_TOO_LARGE",
            message=f"{kind} upload exceeds the {limit}-byte limit",
        )

    header = await upload.read(32)
    await upload.seek(0)
    if not header or not _has_expected_signature(header, kind):
        raise AppException(
            status_code=415,
            code="UNSUPPORTED_UPLOAD_TYPE",
            message=f"{kind} upload has an unsupported file signature",
        )

    content = await upload.read(limit + 1)
    if len(content) > limit:
        raise AppException(
            status_code=413,
            code="UPLOAD_TOO_LARGE",
            message=f"{kind} upload exceeds the {limit}-byte limit",
        )
    return content
