from typing import Literal
from pathlib import PurePath

from fastapi import UploadFile

from app.core.exceptions import AppException


UploadKind = Literal["video", "thumbnail"]
_ALLOWED_TYPES = {
    "video": {"video/mp4"},
    "thumbnail": {"image/jpeg", "image/png"},
}
_ALLOWED_SUFFIXES = {
    "video": {".mp4"},
    "thumbnail": {".jpg", ".jpeg", ".png"},
}


def _has_expected_signature(header: bytes, kind: UploadKind) -> bool:
    if kind == "video":
        if len(header) < 12 or header[4:8] != b"ftyp":
            return False
        ftyp_box_size = int.from_bytes(header[:4], "big")
        return 8 <= ftyp_box_size <= len(header)
    return header.startswith(b"\xff\xd8\xff") or header.startswith(b"\x89PNG\r\n\x1a\n")


async def read_validated_upload(upload: UploadFile, *, limit: int, kind: UploadKind) -> bytes:
    """Read an upload only after checking its declared size and file signature."""
    content_type = (upload.content_type or "").lower()
    suffix = PurePath(upload.filename or "").suffix.lower()
    if content_type not in _ALLOWED_TYPES[kind] or suffix not in _ALLOWED_SUFFIXES[kind]:
        raise AppException(
            status_code=415,
            code="UNSUPPORTED_UPLOAD_TYPE",
            message=f"{kind} upload has an unsupported declared type",
        )
    if upload.size is not None and upload.size > limit:
        raise AppException(
            status_code=413,
            code="UPLOAD_TOO_LARGE",
            message=f"{kind} upload exceeds the {limit}-byte limit",
        )

    header = await upload.read(64)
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
