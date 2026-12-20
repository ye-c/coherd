"""coherd.context 单测：上下文百分比推导（§issue 32）。

密闭：全部走临时目录 + 显式 windows，不读宿主 ~/.pi 或 herdr。
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from coherd import context as C  # noqa: E402

WINDOWS = {
    ("tencent", "deepseek-v4.1-flash-1214"): 1024000,
    ("ali-sg", "deepseek-v4.1-flash-1214"): 1000000,
    ("ali-sg", "deepseek-v4.1-flash"): 1000000,
}


class ContextPctTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _session(self, lines: list[dict], name: str = "s.jsonl") -> Path:
        p = self.dir / name
        p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return p

    def _msg(self, total: int, provider: str = "ali-sg", model: str = "deepseek-v4.1-flash"):
        return {
            "type": "message",
            "message": {
                "role": "assistant",
                "provider": provider,
                "model": model,
                "usage": {"totalTokens": total},
            },
        }

    def test_last_usage_wins(self):
        p = self._session([self._msg(200000), self._msg(477000)])
        self.assertEqual(C.context_pct(str(p), WINDOWS), 47.7)

    def test_provider_matters_for_same_model_id(self):
        # 477000 / 1024000 = 46.6，477000 / 1000000 = 47.7 → 必须按 provider 区分
        p = self._session([self._msg(477000, provider="tencent", model="deepseek-v4.1-flash-1214")])
        self.assertEqual(C.context_pct(str(p), WINDOWS), 46.6)

    def test_model_change_fallback_when_message_lacks_model(self):
        p = self._session(
            [
                {"type": "model_change", "provider": "ali-sg", "modelId": "deepseek-v4.1-flash"},
                self._msg(250000, provider="", model=""),
            ]
        )
        self.assertEqual(C.context_pct(str(p), WINDOWS), 25.0)

    def test_unknown_provider_falls_back_only_when_window_unique(self):
        p = self._session([self._msg(250000, provider="other", model="deepseek-v4.1-flash")])
        self.assertEqual(C.context_pct(str(p), WINDOWS), 25.0)
        # 1214 在 ali-sg / tencent 窗口不同 → 不得回落猜值
        p2 = self._session(
            [self._msg(250000, provider="other", model="deepseek-v4.1-flash-1214")], "s2.jsonl"
        )
        self.assertIsNone(C.context_pct(str(p2), WINDOWS))

    def test_missing_file_or_usage_or_model_is_null(self):
        self.assertIsNone(C.context_pct(str(self.dir / "nope.jsonl"), WINDOWS))
        self.assertIsNone(C.context_pct(None, WINDOWS))
        p = self._session([{"type": "message", "message": {"role": "user"}}])
        self.assertIsNone(C.context_pct(str(p), WINDOWS))
        p2 = self._session([self._msg(250000, model="unknown-model")], "s2.jsonl")
        self.assertIsNone(C.context_pct(str(p2), WINDOWS))

    def test_status_rows_shape_and_null_tolerance(self):
        p = self._session([self._msg(477000)])
        agents = [
            {
                "name": "w1-reviewer",
                "agent_status": "idle",
                "cwd": "/repo",
                "agent": "pi",
                "pane_id": "w1:p2",
                "agent_session": {"kind": "path", "value": str(p)},
            },
            {"name": "w1-executor", "agent_status": "done", "cwd": "/repo"},
        ]
        rows = C.status_rows(agents, WINDOWS)
        self.assertEqual(
            rows,
            [
                {
                    "name": "w1-reviewer",
                    "status": "idle",
                    "cwd": "/repo",
                    "agent": "pi",
                    "context_pct": "47.7%",
                    "pane_id": "w1:p2",
                },
                {
                    "name": "w1-executor",
                    "status": "done",
                    "cwd": "/repo",
                    "agent": None,
                    "context_pct": None,
                    "pane_id": None,
                },
            ],
        )

    def test_load_windows_custom_overrides_store(self):
        home = self.dir / "pi"
        home.mkdir()
        (home / "models-store.json").write_text(
            json.dumps({"ali-sg": {"models": [{"id": "m", "contextWindow": 100}]}})
        )
        (home / "models.json").write_text(
            json.dumps(
                {"providers": {"ali-sg": {"models": [{"id": "m", "contextWindow": 200}]}}}
            )
        )
        self.assertEqual(C.load_windows(home), {("ali-sg", "m"): 200})



class AgentHomeEnvTest(unittest.TestCase):
    """FR8/AC8: 上下文窗口目录遵循 PI_CODING_AGENT_DIR；未设走默认 ~/.pi/agent。"""

    def test_env_overrides_agent_home_and_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "models-store.json").write_text(
                json.dumps({"p": {"models": [{"id": "m", "contextWindow": 777}]}})
            )
            old = os.environ.get("PI_CODING_AGENT_DIR")
            os.environ["PI_CODING_AGENT_DIR"] = str(home)
            try:
                self.assertEqual(C.agent_home(), home)
                self.assertEqual(C.load_windows(), {("p", "m"): 777})
            finally:
                if old is None:
                    os.environ.pop("PI_CODING_AGENT_DIR", None)
                else:
                    os.environ["PI_CODING_AGENT_DIR"] = old

    def test_default_home_without_env(self):
        old = os.environ.pop("PI_CODING_AGENT_DIR", None)
        try:
            self.assertEqual(C.agent_home(), Path.home() / ".pi" / "agent")
        finally:
            if old is not None:
                os.environ["PI_CODING_AGENT_DIR"] = old

if __name__ == "__main__":
    unittest.main()
