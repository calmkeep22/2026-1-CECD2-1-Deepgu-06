"""Delivery of detected events, checked over real HTTP against a stand-in backend."""

import email
import hashlib
import hmac
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np


AI_ROOT = Path(__file__).resolve().parents[1]
if str(AI_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_ROOT))

import worker_event_payload as worker
from event_outbox import EventOutbox


SECRET = "test-callback-secret"
CAMERA = "camera-01"
EVENT_ID = "20270101T100007Z_camera-01_fight"
CLIP = b"\x00\x00\x00\x18ftypmp42" + bytes(range(128, 256)) * 50
THUMBNAILS = [b"\xff\xd8\xff thumbnail 1", b"\xff\xd8\xff thumbnail 2"]


class FakeBackend(ThreadingHTTPServer):
    """Follows the rules of the real endpoint that matter for delivery.

    It checks signatures, accepts each nonce once, refuses unknown cameras, and
    stores a (camera, event ID) pair only once. `answers` scripts the next
    responses: a status code, or "lost" to store the event but never answer.
    """

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/internal/event-payloads"
        self.answers = []
        self.requests = 0
        self.stored = {}
        self.nonces = set()
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        backend = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        backend.requests += 1
        answer = backend.answers.pop(0) if backend.answers else 201
        if answer not in (201, "lost"):
            return self._reply(answer, "SCRIPTED")
        if not self._is_signed(body):
            return self._reply(401, "UNAUTHORIZED")

        raw = b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body
        form = {
            part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
            for part in email.message_from_bytes(raw).get_payload()
        }
        if form["camera_id"].decode() != CAMERA:
            return self._reply(404, "CAMERA_NOT_FOUND")
        for index, event in enumerate(json.loads(form["payload"])["events"]):
            prefix = f"event_{index}_"
            media = [data for name, data in form.items() if name.startswith(prefix)]
            backend.stored.setdefault((CAMERA, event["event_id"]), (event, media))
        if answer == 201:
            self._reply(201, "CREATED")

    def _is_signed(self, body):
        timestamp = self.headers["X-Internal-Timestamp"]
        nonce = self.headers["X-Internal-Nonce"]
        body_hash = hashlib.sha256(body).hexdigest()
        message = f"{timestamp}\n{nonce}\nPOST\n{self.path}\n{body_hash}".encode()
        expected = hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()
        fresh = nonce not in self.server.nonces
        self.server.nonces.add(nonce)
        return fresh and hmac.compare_digest(expected, self.headers["X-Internal-Signature"])

    def _reply(self, status, code):
        content = json.dumps({"error": {"code": code}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        pass


class DeliveryTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.backend = FakeBackend()
        self.addCleanup(self.backend.close)
        for name, value in (
            ("EVENT_PAYLOAD_API", self.backend.url),
            ("CALLBACK_SECRET", SECRET),
            ("PUBLIC_MEDIA_BASE_URL", ""),
        ):
            patcher = mock.patch.object(worker, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.seconds = 0.0
        self.outbox = self.open_outbox()

    def open_outbox(self):
        return EventOutbox(
            self.root / "outbox", worker._deliver_payload, clock=lambda: self.seconds
        )

    def waiting(self, state="pending"):
        return sorted(path.name for path in (self.root / "outbox" / state).iterdir())

    def stored_ids(self):
        return [event_id for _, event_id in self.backend.stored]

    def run_directory(self):
        """The files the pipeline leaves for one event. The worker deletes them."""
        directory = Path(tempfile.mkdtemp(dir=self.root))
        (directory / "media").mkdir()
        (directory / "media" / "clip.mp4").write_bytes(CLIP)
        for index, content in enumerate(THUMBNAILS, start=1):
            (directory / "media" / f"thumb_{index}.jpg").write_bytes(content)
        return directory

    @staticmethod
    def event(directory, **values):
        return {
            "event_id": EVENT_ID,
            "label": "fight",
            "confidence": 0.9,
            "clip_video_path": str(directory / "media" / "clip.mp4"),
            "thumbnail_urls": ["media/thumb_1.jpg", "media/thumb_2.jpg"],
            **values,
        }

    def save_event(self, event_id=EVENT_ID, camera_id=CAMERA):
        directory = self.run_directory()
        event = self.event(directory, event_id=event_id)
        payload = {"stream_id": camera_id, "output_dir": str(directory), "events": [event]}
        self.outbox.save(payload, event)
        shutil.rmtree(directory)


class EventOutboxTests(DeliveryTestCase):
    def test_event_waits_out_a_backend_outage(self):
        self.backend.answers = [503, 503]
        self.save_event()

        # Retries come after 2 and then 4 seconds.
        requests_by_second = []
        for self.seconds in range(8):
            self.outbox.deliver_due()
            requests_by_second.append(self.backend.requests)

        self.assertEqual(requests_by_second, [1, 1, 2, 2, 2, 2, 3, 3])
        _, media = self.backend.stored[(CAMERA, EVENT_ID)]
        self.assertEqual(media, [CLIP, *THUMBNAILS])
        self.assertEqual(self.waiting(), [])

    def test_unsent_event_is_sent_after_a_restart(self):
        with mock.patch.object(worker, "EVENT_PAYLOAD_API", "http://127.0.0.1:1/unreachable"):
            self.save_event()
            self.outbox.deliver_due()
        self.assertEqual(self.waiting(), [EVENT_ID])

        self.open_outbox().deliver_due()

        self.assertEqual(self.stored_ids(), [EVENT_ID])

    def test_lost_answer_does_not_store_the_event_twice(self):
        self.backend.answers = ["lost"]
        self.save_event()

        self.outbox.deliver_due()
        self.assertEqual(self.waiting(), [EVENT_ID])
        self.seconds = 2
        self.outbox.deliver_due()

        self.assertEqual(self.backend.requests, 2)
        self.assertEqual(self.stored_ids(), [EVENT_ID])
        self.assertEqual(self.waiting(), [])

    def test_refused_event_does_not_block_the_next_one(self):
        refused = "20270101T100001Z_deleted-camera_fight"
        self.save_event(refused, camera_id="deleted-camera")
        self.save_event()

        self.outbox.deliver_due()
        self.seconds = 3600
        self.outbox.deliver_due()

        self.assertEqual(self.stored_ids(), [EVENT_ID])
        self.assertEqual(self.waiting("rejected"), [refused])
        self.assertEqual(self.backend.requests, 2)

    def test_wrong_address_does_not_discard_the_event(self):
        self.backend.answers = [404]
        self.save_event()

        self.outbox.deliver_due()

        self.assertEqual(self.waiting(), [EVENT_ID])

    def test_full_outbox_drops_the_oldest_event(self):
        names = [f"20270101T10000{index}Z_camera-01_fight" for index in range(3)]
        for name in names:
            self.save_event(name)

        with mock.patch("event_outbox.MAX_PENDING_EVENTS", 2):
            self.outbox.deliver_due()

        self.assertEqual(self.stored_ids(), names[1:])

    def wait_until_sent(self):
        deadline = time.monotonic() + 5
        while self.waiting() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.stored_ids(), [EVENT_ID])

    def test_background_sender_delivers_at_once(self):
        self.outbox.start()
        self.save_event()

        self.wait_until_sent()

    def test_background_sender_survives_a_disk_error(self):
        failing = _fail_once(self.outbox.deliver_due, on_call=1)
        with (
            mock.patch("event_outbox.RETRY_BASE_SEC", 0.01),
            mock.patch.object(self.outbox, "deliver_due", side_effect=failing),
        ):
            self.outbox.start()
            self.save_event()
            self.wait_until_sent()


class WorkerLoopTests(DeliveryTestCase):
    """Runs the worker loop over a stream with one incident from second 7 to 10.

    Every window that shows the incident detects it again, but the cooldown lets
    the worker report it only once within the 12 seconds that these tests cover.
    """

    FPS = 10
    START = datetime(2027, 1, 1, 10, 0, 0, tzinfo=timezone.utc)

    def watch_stream(self, labels=("fight",), seconds=12):
        stop_event = threading.Event()
        frames_read = 0
        window_length = 0
        now = self.START

        def read():
            nonlocal frames_read, now
            if frames_read == seconds * self.FPS:
                stop_event.set()
                return False, None
            now += timedelta(seconds=1 / self.FPS)
            frames_read += 1
            if frames_read % self.FPS == 0:
                self.seconds += 1
                self.outbox.deliver_due()
            return True, np.zeros((4, 4, 3), dtype=np.uint8)

        def save_temp_clip(frames, _fps):
            nonlocal window_length
            window_length = len(frames)
            return str(self.root / "window.mp4")

        def detect(_video, _config, **_options):
            directory = self.run_directory()
            first = frames_read - window_length
            start = max(7 * self.FPS - first, 0)
            end = min(10 * self.FPS, frames_read) - first
            events = []
            if end > start:
                events = [
                    self.event(
                        directory,
                        label=label,
                        start_time_sec=start / self.FPS,
                        end_time_sec=end / self.FPS,
                    )
                    for label in labels
                ]
            return {
                "output_dir": str(directory),
                "event_payload": {"stream_id": CAMERA, "events": events},
            }

        capture = mock.Mock()
        capture.get.return_value = float(self.FPS)
        capture.read.side_effect = read
        with (
            mock.patch.object(worker, "_load_runtime_config", return_value={}),
            mock.patch.object(worker, "_warmup_vlm"),
            mock.patch.object(worker, "_log_score_summary"),
            mock.patch.object(worker, "_request_stream_url", return_value="rtmp://media/live/x"),
            mock.patch.object(worker, "_now_utc", side_effect=lambda: now),
            mock.patch.object(worker, "_save_temp_clip", side_effect=save_temp_clip),
            mock.patch.object(worker, "run_single_video_pipeline", side_effect=detect),
            mock.patch.object(worker.cv2, "VideoCapture", return_value=capture),
        ):
            worker.run_stream(None, CAMERA, None, None, stop_event, outbox=self.outbox)

    def stored_labels(self):
        return sorted(event["label"] for event, _ in self.backend.stored.values())

    def test_incident_reaches_the_backend_after_a_failed_post(self):
        self.backend.answers = [503]

        self.watch_stream()

        self.assertEqual(self.backend.requests, 2)
        self.assertEqual(self.stored_labels(), ["fight"])
        self.assertEqual(self.waiting(), [])

    def test_next_window_saves_only_what_did_not_fit_on_the_disk(self):
        # Each event copies three files, so the first event fits and the second fails.
        failing_copy = _fail_once(shutil.copyfile, on_call=5)
        with mock.patch("event_outbox.shutil.copyfile", side_effect=failing_copy):
            self.watch_stream(labels=("fight", "fall"))

        self.assertEqual(self.stored_labels(), ["fall", "fight"])
        self.assertEqual(self.waiting("staging"), [])

    def test_event_ids_are_unique_sorted_by_time_and_fit_the_backend(self):
        def new_id(second, camera_id=CAMERA, label="fight"):
            started_at = self.START + timedelta(seconds=second)
            return worker._new_event_id(camera_id, label, started_at)

        self.assertNotEqual(new_id(0), new_id(0))
        self.assertLess(new_id(9, camera_id="z"), new_id(10, camera_id="a"))
        longest = new_id(0, camera_id="c" * 50, label="a/b " * 25)
        self.assertLessEqual(len(longest), 120)
        self.assertNotIn("/", longest)


def _fail_once(function, on_call):
    calls = 0

    def wrapper(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == on_call:
            raise OSError("No space left on device")
        return function(*args, **kwargs)

    return wrapper


if __name__ == "__main__":
    unittest.main()
