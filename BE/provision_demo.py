"""Provision the restricted portfolio user and assign one existing camera.

Usage:
    python provision_demo.py --email demo@deepgu.cloud --camera-id test1
"""

import argparse
import secrets
import sys
from datetime import UTC, datetime

sys.path.append(".")

from app.core.auth import hash_password
from app.core.database import SessionLocal
from app.models.camera import Camera
from app.models.camera_assignment import CameraAssignment
from app.models.user import User


def provision_demo(email: str, camera_id: str, name: str) -> None:
    db = SessionLocal()
    try:
        camera = db.query(Camera).filter(Camera.camera_id == camera_id).first()
        if not camera:
            raise RuntimeError(f"카메라를 찾을 수 없습니다: {camera_id}")

        now = datetime.now(UTC).replace(tzinfo=None)
        user = db.query(User).filter(User.email == email).first()
        if user and user.role != "USER":
            raise RuntimeError("기존 관리자 계정은 데모 계정으로 사용할 수 없습니다.")

        random_password_hash = hash_password(secrets.token_urlsafe(48))
        if not user:
            user = User(
                email=email,
                password_hash=random_password_hash,
                name=name,
                role="USER",
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            )
            db.add(user)
            db.flush()
        else:
            user.status = "ACTIVE"
            user.updated_at = now

        # The demo account can only be entered through /api/auth/demo.
        # Rotating to an unknown value also disables any previously shared password.
        user.password_hash = random_password_hash

        assignment = (
            db.query(CameraAssignment)
            .filter(
                CameraAssignment.user_id == user.id,
                CameraAssignment.camera_id == camera.id,
            )
            .first()
        )
        if not assignment:
            db.add(CameraAssignment(user_id=user.id, camera_id=camera.id, created_at=now))

        db.commit()
        print(f"데모 계정 준비 완료: {email} -> {camera_id}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--camera-id", required=True)
    parser.add_argument("--name", default="포트폴리오 체험자")
    args = parser.parse_args()
    provision_demo(args.email, args.camera_id, args.name)
