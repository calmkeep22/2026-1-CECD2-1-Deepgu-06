import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit


def sign_prepared_request(prepared, secret: str) -> None:
    body = prepared.body or b""
    if isinstance(body, str):
        body = body.encode()
    if not isinstance(body, bytes):
        raise TypeError("signed internal requests require a buffered request body")
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    path = urlsplit(prepared.url).path
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{prepared.method.upper()}\n{path}\n{body_hash}".encode()
    signature = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
    prepared.headers["X-Internal-Timestamp"] = timestamp
    prepared.headers["X-Internal-Nonce"] = nonce
    prepared.headers["X-Internal-Signature"] = signature
