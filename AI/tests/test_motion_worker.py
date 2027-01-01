import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import yaml


AI_ROOT = Path(__file__).resolve().parents[1]
SLOWFAST_ROOT = AI_ROOT / "slowfast"
for path in (AI_ROOT, SLOWFAST_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from models.fast.infer import FastViolenceScorer
from models.vlm.infer import BedrockVLMProvider
from pipeline.event_payload import _build_model_info


class FakeBedrockClient:
    def converse(self, **kwargs):
        return {
            "output": {"message": {"content": [{"text": '{"label":"fight","confidence":0.9}'}]}},
            "usage": {"inputTokens": 1200, "outputTokens": 30},
            "metrics": {"latencyMs": 450},
        }


class MotionWorkerTests(unittest.TestCase):
    def test_production_config_defaults_to_cpu_motion_only(self):
        config_path = SLOWFAST_ROOT / "configs" / "production_motion_bedrock.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertIsNone(config["fast_model"]["checkpoint_path"])
        self.assertEqual(config["fast_model"]["fallback_mode"], "heuristic")
        self.assertEqual(config["fast_model"]["device"], "cpu")
        self.assertFalse(config["vlm"]["enabled"])
        self.assertEqual(config["vlm"]["provider"], "bedrock")

    def test_motion_gate_scores_static_and_changed_frames(self):
        scorer = FastViolenceScorer({"checkpoint_path": None, "fallback_mode": "heuristic"})
        black = np.zeros((16, 16, 3), dtype=np.uint8)
        white = np.full((16, 16, 3), 255, dtype=np.uint8)

        static_score = scorer.score_clips([{"frames": [black, black]}], {})[0]
        changed_score = scorer.score_clips([{"frames": [black, white]}], {})[0]

        self.assertEqual(static_score, 0.0)
        self.assertEqual(changed_score, 1.0)

    def test_event_metadata_supports_missing_checkpoint(self):
        config = {
            "fast_model": {"checkpoint_path": None, "fallback_mode": "heuristic"},
            "vlm": {"provider": "bedrock", "sampled_frames": 12},
            "_meta": {"config_path": "production_motion_bedrock.yaml"},
        }

        info = _build_model_info(config)

        self.assertIsNone(info["fast_checkpoint"])
        self.assertEqual(info["fast_stage"], "heuristic")

    def test_bedrock_provider_logs_billable_usage(self):
        provider = BedrockVLMProvider(
            {"model_id": "test-model", "region": "us-east-1", "sampled_frames": 1}
        )
        provider._client = FakeBedrockClient()
        frame = np.zeros((8, 8, 3), dtype=np.uint8)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            response = provider.invoke({"frames": [frame]}, "test prompt")

        self.assertIn('"label":"fight"', response)
        self.assertIn("input_tokens=1200", stdout.getvalue())
        self.assertIn("output_tokens=30", stdout.getvalue())

    def test_runtime_environment_overrides(self):
        import worker_event_payload

        env = {
            "AI_OUTPUT_ROOT": "/tmp/deepgu-ai-test",
            "MOTION_START_SCORE": "0.25",
            "MOTION_END_SCORE": "0.20",
            "BEDROCK_ENABLED": "true",
            "BEDROCK_MODEL_ID": "override-model",
            "BEDROCK_REGION": "ap-northeast-1",
            "BEDROCK_MAX_CALLS_PER_HOUR": "12",
            "BEDROCK_MIN_CALL_INTERVAL_SECONDS": "3",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            config = worker_event_payload._load_runtime_config(None, "camera-1")

        self.assertEqual(config["project"]["output_root"], "/tmp/deepgu-ai-test")
        self.assertEqual(config["thresholds"]["start_score"], 0.25)
        self.assertEqual(config["thresholds"]["end_score"], 0.20)
        self.assertTrue(config["vlm"]["enabled"])
        self.assertEqual(config["vlm"]["model_id"], "override-model")
        self.assertEqual(config["vlm"]["region"], "ap-northeast-1")
        self.assertEqual(config["vlm"]["max_calls_per_hour"], 12)
        self.assertEqual(config["vlm"]["min_call_interval_sec"], 3.0)

    def test_bedrock_provider_enforces_hourly_call_cap(self):
        provider = BedrockVLMProvider(
            {
                "model_id": "rate-limit-test-model",
                "region": "us-east-1",
                "sampled_frames": 1,
                "max_calls_per_hour": 1,
                "min_call_interval_sec": 0,
            }
        )
        provider._client = FakeBedrockClient()
        frame = np.zeros((8, 8, 3), dtype=np.uint8)

        provider.invoke({"frames": [frame]}, "test prompt")
        with self.assertRaisesRegex(RuntimeError, "hourly call limit"):
            provider.invoke({"frames": [frame]}, "test prompt")

    def test_stream_url_uses_short_lived_backend_token(self):
        import worker_event_payload

        response = mock.MagicMock()
        response.json.return_value = {
            "data": {"stream_key": "stream 01", "token": "signed.token/value"}
        }
        session = mock.MagicMock()
        session.__enter__.return_value.send.return_value = response

        with (
            mock.patch.object(worker_event_payload, "STREAM_TOKEN_API", "http://backend/internal/ai/stream-token"),
            mock.patch.object(worker_event_payload, "AI_MEDIA_RTMP_BASE_URL", "rtmp://10.0.2.10:1935"),
            mock.patch.object(worker_event_payload, "CALLBACK_SECRET", "shared-secret"),
            mock.patch.object(worker_event_payload.requests, "Session", return_value=session),
        ):
            stream_url = worker_event_payload._request_stream_url("camera-01")

        self.assertEqual(
            stream_url,
            "rtmp://10.0.2.10:1935/live/stream%2001?token=signed.token%2Fvalue",
        )
        prepared = session.__enter__.return_value.send.call_args.args[0]
        self.assertEqual(len(prepared.headers["X-Internal-Signature"]), 64)

    def test_stream_url_logging_redacts_token(self):
        import worker_event_payload

        self.assertEqual(
            worker_event_payload._redact_url("rtmp://media/live/camera?token=secret"),
            "rtmp://media/live/camera",
        )

    def test_camera_discovery_uses_signed_internal_request(self):
        import worker_event_payload

        response = mock.MagicMock()
        response.json.return_value = {
            "data": {
                "cameras": [
                    {"camera_id": "camera-01"},
                    {"camera_id": "camera-02"},
                ]
            }
        }
        session = mock.MagicMock()
        session.__enter__.return_value.send.return_value = response

        with (
            mock.patch.object(
                worker_event_payload,
                "CAMERA_DISCOVERY_API",
                "http://backend/internal/ai/cameras",
            ),
            mock.patch.object(worker_event_payload, "CALLBACK_SECRET", "shared-secret"),
            mock.patch.object(worker_event_payload.requests, "Session", return_value=session),
        ):
            camera_ids = worker_event_payload._request_active_camera_ids()

        self.assertEqual(camera_ids, ["camera-01", "camera-02"])
        prepared = session.__enter__.return_value.send.call_args.args[0]
        self.assertEqual(prepared.method, "GET")
        self.assertEqual(len(prepared.headers["X-Internal-Signature"]), 64)

    def test_stream_cleanup_works_when_debug_snippets_are_disabled(self):
        import worker_event_payload

        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        capture = mock.MagicMock()
        capture.isOpened.return_value = True
        capture.get.return_value = 1.0
        capture.read.return_value = (True, frame)
        stop_event = mock.MagicMock()
        stop_event.is_set.side_effect = [False, False, True, True]

        with tempfile.TemporaryDirectory() as temp_root:
            clip_path = Path(temp_root) / "clip.mp4"
            clip_path.write_bytes(b"clip")
            output_dir = Path(temp_root) / "run"
            output_dir.mkdir()
            result = {
                "output_dir": str(output_dir),
                "event_payload": {"events": []},
            }

            with (
                mock.patch.object(worker_event_payload, "DEBUG_SAVE_SNIPPET_DIR", ""),
                mock.patch.object(worker_event_payload, "KEEP_RUN_ARTIFACTS", False),
                mock.patch.object(worker_event_payload, "_load_runtime_config", return_value={}),
                mock.patch.object(worker_event_payload, "_warmup_vlm"),
                mock.patch.object(worker_event_payload, "_request_stream_url", return_value="rtmp://media/live/test"),
                mock.patch.object(worker_event_payload.cv2, "VideoCapture", return_value=capture),
                mock.patch.object(worker_event_payload, "_estimate_stride_frames", return_value=1),
                mock.patch.object(worker_event_payload, "_estimate_buffer_frames", return_value=1),
                mock.patch.object(worker_event_payload, "_minimum_ready_frames", return_value=1),
                mock.patch.object(worker_event_payload, "_save_temp_clip", return_value=str(clip_path)),
                mock.patch.object(worker_event_payload, "run_single_video_pipeline", return_value=result),
                mock.patch.object(worker_event_payload, "_log_score_summary"),
                mock.patch.object(worker_event_payload, "_absolutize_events", return_value={"events": []}),
                mock.patch.object(worker_event_payload, "_filter_new_events", return_value={"events": []}),
            ):
                worker_event_payload.run_stream(
                    None, "camera-01", None, None, stop_event, outbox=mock.Mock()
                )

            self.assertFalse(output_dir.exists())


if __name__ == "__main__":
    unittest.main()
