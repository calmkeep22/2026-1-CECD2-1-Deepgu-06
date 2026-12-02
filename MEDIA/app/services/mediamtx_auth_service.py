import logging
from jose import JWTError, jwt

from app.core.config import settings


logger = logging.getLogger(__name__)


def authorize_mediamtx_request(payload: dict) -> bool:
    action = payload.get("action", "")
    path = payload.get("path", "")
    protocol = payload.get("protocol", "")

    if action == "publish":
        allowed = _authorize_token(
            payload.get("token", ""),
            requested_path=path,
            required_action="publish",
            token_type="media-publish",
        )
    elif action == "read":
        allowed = _authorize_token(
            payload.get("token", ""),
            requested_path=path,
            required_action="read",
            token_type="media",
        )
    else:
        allowed = False

    if not allowed:
        logger.warning(
            "mediamtx authentication denied action=%s path=%s protocol=%s ip=%s",
            action,
            path,
            protocol,
            payload.get("ip", ""),
        )
    return allowed


def _authorize_token(
    token: str,
    *,
    requested_path: str,
    required_action: str,
    token_type: str,
) -> bool:
    if not token:
        return False
    try:
        claims = jwt.decode(
            token,
            settings.media_token_secret,
            algorithms=[settings.media_token_algorithm],
            issuer=settings.media_token_issuer,
            audience=settings.media_token_audience,
        )
    except JWTError:
        return False

    return (
        claims.get("type") == token_type
        and claims.get("path") == requested_path
        and required_action in claims.get("actions", [])
    )
