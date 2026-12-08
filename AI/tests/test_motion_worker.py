import contextlib
import io
import os
import sys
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
    def test_production_config_uses_motion_gate_and_bedrock(self):
        config_path = SLOWFAST_ROOT / "configs" / "production_motion_bedrock.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

        self.assertIsNone(config["fast_model"]["checkpoint_path"])
        self.assertEqual(config["fast_model"]["fallback_mode"], "heuristic")
        self.assertEqual(config["fast_model"]["device"], "cpu")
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
            "BEDROCK_MODEL_ID": "override-model",
            "BEDROCK_REGION": "ap-northeast-1",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            config = worker_event_payload._load_runtime_config(None, "camera-1")

        self.assertEqual(config["project"]["output_root"], "/tmp/deepgu-ai-test")
        self.assertEqual(config["thresholds"]["start_score"], 0.25)
        self.assertEqual(config["thresholds"]["end_score"], 0.20)
        self.assertEqual(config["vlm"]["model_id"], "override-model")
        self.assertEqual(config["vlm"]["region"], "ap-northeast-1")


if __name__ == "__main__":
    unittest.main()
