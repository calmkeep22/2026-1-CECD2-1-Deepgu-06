import asyncio
import logging
from contextlib import contextmanager

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.database import BackgroundSessionLocal, background_engine
from app.core.enums import CameraStatus
from app.core.exceptions import AppException
from app.models.camera import Camera
from app.services.stream_service import StreamService


logger = logging.getLogger(__name__)

RECOVERABLE_CAMERA_STATUSES = {
    CameraStatus.STARTING.value,
    CameraStatus.RUNNING.value,
}


@contextmanager
def _reconciliation_leader():
    """Elect one backend instance per cycle using a MySQL advisory lock."""
    connection = background_engine.connect()
    acquired = False
    try:
        acquired = connection.execute(
            text("SELECT GET_LOCK(:name, 0)"),
            {"name": settings.stream_reconcile_lock_name},
        ).scalar_one() == 1
        yield acquired
    finally:
        if acquired:
            try:
                connection.execute(
                    text("SELECT RELEASE_LOCK(:name)"),
                    {"name": settings.stream_reconcile_lock_name},
                )
            except Exception:
                logger.warning("failed to release reconciliation leader lock", exc_info=True)
        connection.close()


async def _reconcile_as_leader() -> tuple[int, int]:
    db = BackgroundSessionLocal()
    try:
        camera_ids = list(
            db.execute(
                select(Camera.camera_id).where(
                    Camera.active.is_(True),
                    Camera.desired_status == CameraStatus.RUNNING.value,
                )
            ).scalars().all()
        )
    except SQLAlchemyError:
        db.rollback()
        db.close()
        logger.exception("failed to load active streams for reconciliation")
        return 0, 1

    recovered = 0
    failed = 0
    service = StreamService(db)
    try:
        for camera_id in camera_ids:
            try:
                if await service.recover_stream_registration(camera_id):
                    recovered += 1
            except AppException as exc:
                failed += 1
                logger.warning(
                    "stream reconciliation failed camera=%s code=%s message=%s",
                    camera_id,
                    exc.code,
                    exc.message,
                )
            except Exception:
                failed += 1
                db.rollback()
                logger.exception(
                    "unexpected stream reconciliation failure camera=%s",
                    camera_id,
                )
    finally:
        db.close()

    if camera_ids:
        logger.info(
            "stream reconciliation finished candidates=%s recovered=%s failed=%s",
            len(camera_ids),
            recovered,
            failed,
        )
    return recovered, failed


async def reconcile_active_streams_once() -> tuple[int, int]:
    """Re-register DB-active streams on only one elected backend instance."""
    try:
        with _reconciliation_leader() as leader:
            if not leader:
                return 0, 0
            return await _reconcile_as_leader()
    except Exception:
        logger.exception("failed to elect stream reconciliation leader")
        return 0, 1


async def run_stream_reconciliation_loop() -> None:
    """Run immediately at startup, then periodically until the app shuts down."""
    while True:
        try:
            await reconcile_active_streams_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("stream reconciliation cycle failed")
        await asyncio.sleep(settings.stream_reconcile_interval_seconds)
