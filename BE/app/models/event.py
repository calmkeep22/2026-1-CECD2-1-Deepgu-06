from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.base import Base
from app.core.enums import EventStatus


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("camera_id", "ai_event_id", name="uq_events_camera_ai_event"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    camera_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("cameras.camera_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    ai_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    anomaly_type: Mapped[str] = mapped_column(String(100), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    s3_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    thumbnail_s3_keys: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=EventStatus.UNREVIEWED.value
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    camera = relationship("Camera", back_populates="events")
