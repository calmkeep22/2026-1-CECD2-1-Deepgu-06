"""Keep detected events on disk until the backend has stored them.

The worker drops its frames and run files right after a detection, so an event that
cannot be sent at that moment exists nowhere else.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple


MAX_PENDING_EVENTS = 500
MAX_REJECTED_EVENTS = 50
RETRY_BASE_SEC = 2.0
RETRY_MAX_SEC = 60.0


class PermanentDeliveryError(Exception):
    """The backend refused the event itself, so sending it again cannot help."""


class EventOutbox:
    """Unsent events as directories, drained by one background thread.

    Camera threads only add events. Only the sender removes them, so an event
    leaves the disk after the backend has answered for it.
    """

    def __init__(
        self,
        root: Path,
        send: Callable[[Dict], object],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._send = send
        self._clock = clock
        self._pending = Path(root) / "pending"
        self._rejected = Path(root) / "rejected"
        self._staging = Path(root) / "staging"
        # Event directory name -> (last delay, time of the next attempt).
        self._retries: Dict[str, Tuple[float, float]] = {}
        self._wakeup = threading.Event()

        # A crash can leave a half-copied event behind. It was never accepted.
        shutil.rmtree(self._staging, ignore_errors=True)
        for directory in (self._pending, self._rejected, self._staging):
            directory.mkdir(parents=True, exist_ok=True)

    def start(self) -> None:
        """Send in the background, beginning with events left by the last run."""
        unsent = len(self._oldest_first(self._pending))
        if unsent:
            print(f"[event_outbox] resuming {unsent} unsent event(s)")
        threading.Thread(target=self._run, name="event-outbox", daemon=True).start()

    def save(self, payload: Dict, event: Dict) -> None:
        """Store one event of a payload with its media, so that a restart keeps it."""
        staged = self._staging / uuid.uuid4().hex
        try:
            self._write(staged, payload, event)
            # The sender never sees a half-copied event.
            staged.rename(self._pending / event["event_id"])
        except OSError:
            # Most likely a full disk, so do not leave the partial copy on it.
            shutil.rmtree(staged, ignore_errors=True)
            raise
        self._wakeup.set()

    def deliver_due(self) -> None:
        """Try every event whose retry time has come, oldest first."""
        self._keep_newest(self._pending, MAX_PENDING_EVENTS)
        for directory in self._oldest_first(self._pending):
            last_delay, retry_at = self._retries.get(directory.name, (0.0, 0.0))
            if self._clock() < retry_at:
                continue
            try:
                self._deliver(directory)
            except PermanentDeliveryError as exc:
                self._reject(directory, exc)
            except Exception as exc:
                delay = min(last_delay * 2 or RETRY_BASE_SEC, RETRY_MAX_SEC)
                self._retries[directory.name] = (delay, self._clock() + delay)
                print(
                    f"[event_outbox] send failed event_id={directory.name} "
                    f"retry_in={delay:.0f}s error={exc}"
                )
            else:
                waited = time.time() - directory.stat().st_mtime
                self._discard(directory)
                # The backend is answering again, so do not keep the others waiting.
                self._retries.clear()
                print(f"[event_outbox] delivered event_id={directory.name} waited={waited:.1f}s")

    def _run(self) -> None:
        while True:
            self._wakeup.clear()
            try:
                self.deliver_due()
                delay = self._seconds_until_due()
            except Exception as exc:
                # A disk error must not end the only thread that sends events.
                print(f"[event_outbox] sender error: {exc}")
                delay = RETRY_BASE_SEC
            self._wakeup.wait(delay)

    def _seconds_until_due(self) -> Optional[float]:
        due_times = [
            self._retries.get(directory.name, (0.0, 0.0))[1]
            for directory in self._oldest_first(self._pending)
        ]
        return max(min(due_times) - self._clock(), 0.0) if due_times else None

    def _deliver(self, directory: Path) -> None:
        try:
            payload = self._read(directory)
        except (OSError, ValueError) as exc:
            raise PermanentDeliveryError(f"stored event is unreadable: {exc}") from exc
        self._send(payload)

    def _reject(self, directory: Path, reason: Exception) -> None:
        print(f"[event_outbox] rejected event_id={directory.name} reason={reason}")
        target = self._rejected / directory.name
        if target.exists():
            self._discard(target)
        directory.rename(target)
        self._keep_newest(self._rejected, MAX_REJECTED_EVENTS)

    def _keep_newest(self, parent: Path, limit: int) -> None:
        for directory in self._oldest_first(parent)[:-limit]:
            print(f"[event_outbox] dropped event_id={directory.name}: {parent.name} is full")
            self._discard(directory)

    def _discard(self, directory: Path) -> None:
        # Rename first, so a crash cannot leave a half-deleted event to be sent.
        trash = self._staging / uuid.uuid4().hex
        directory.rename(trash)
        shutil.rmtree(trash, ignore_errors=True)

    @staticmethod
    def _oldest_first(parent: Path) -> List[Path]:
        # Event IDs begin with the incident time, so names sort by age.
        return sorted(path for path in parent.iterdir() if path.is_dir())

    @staticmethod
    def _write(directory: Path, payload: Dict, event: Dict) -> None:
        directory.mkdir()
        event = dict(event)
        clip_path = event.get("clip_video_path")
        if clip_path and Path(clip_path).is_file():
            event["clip_video_path"] = Path(clip_path).name
            shutil.copyfile(clip_path, directory / event["clip_video_path"])
        for thumbnail in event.get("thumbnail_urls", []):
            source = Path(payload["output_dir"]) / thumbnail
            if source.is_file():
                target = directory / thumbnail
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        stored = {**payload, "events": [event]}
        (directory / "payload.json").write_text(
            json.dumps(stored, ensure_ascii=False), encoding="utf-8"
        )

    @staticmethod
    def _read(directory: Path) -> Dict:
        payload = json.loads((directory / "payload.json").read_text(encoding="utf-8"))
        payload["output_dir"] = str(directory)
        for event in payload["events"]:
            if event.get("clip_video_path"):
                event["clip_video_path"] = str(directory / event["clip_video_path"])
        return payload
