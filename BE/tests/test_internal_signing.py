import hashlib
import hmac

from app.core.internal_auth import signature_payload
from app.core.request_signing import sign_request


def test_backend_signer_matches_internal_verifier_canonical_form():
    secret = "shared-internal-secret"
    body, headers = sign_request(
        secret=secret,
        method="POST",
        url="http://media.internal:9000/streams/start?ignored=query",
        payload={"camera_id": "camera-01", "operation_version": 3},
    )

    canonical = signature_payload(
        timestamp=headers["X-Internal-Timestamp"],
        nonce=headers["X-Internal-Nonce"],
        method="POST",
        path="/streams/start",
        body=body,
    )
    expected = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()

    assert hmac.compare_digest(headers["X-Internal-Signature"], expected)
    assert len(headers["X-Internal-Nonce"]) >= 16


def test_signature_changes_when_body_is_tampered():
    secret = "shared-internal-secret"
    body, headers = sign_request(
        secret=secret,
        method="POST",
        url="http://media.internal:9000/streams/stop",
        payload={"camera_id": "camera-01"},
    )
    tampered = body.replace(b"camera-01", b"camera-02")
    canonical = signature_payload(
        timestamp=headers["X-Internal-Timestamp"],
        nonce=headers["X-Internal-Nonce"],
        method="POST",
        path="/streams/stop",
        body=tampered,
    )
    tampered_signature = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()

    assert not hmac.compare_digest(headers["X-Internal-Signature"], tampered_signature)
