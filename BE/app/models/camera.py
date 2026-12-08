from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import CameraStatus
from app.core.base import Base


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    camera_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    stream_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=CameraStatus.INACTIVE.value)
    desired_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=CameraStatus.STOPPED.value
    )
    operation_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    stream_sessions = relationship(
        "StreamSession",
        back_populates="camera",
        cascade="all, delete-orphan",
    )

    events = relationship(
        "Event",
        back_populates="camera",
        passive_deletes=True,
    )

    assignments = relationship(
        "CameraAssignment",
        back_populates="camera",
        cascade="all, delete-orphan",
    )

    stream_commands = relationship(
        "StreamCommandOutbox",
        back_populates="camera",
        cascade="all, delete-orphan",
    )
