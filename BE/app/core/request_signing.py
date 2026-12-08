import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlsplit


def sign_request(
    *,
    secret: str,
    method: str,
    url: str,
    payload: dict | None = None,
) -> tuple[bytes, dict[str, str]]:
    body = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if payload is not None
        else b""
    )
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    path = urlsplit(url).path
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{body_hash}".encode()
    signature = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
    headers = {
        "X-Internal-Timestamp": timestamp,
        "X-Internal-Nonce": nonce,
        "X-Internal-Signature": signature,
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return body, headers
