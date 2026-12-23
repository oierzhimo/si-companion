"""Unit tests for Si Cloud Run Gateway & Backend Control Plane."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

CLOUD_DIR = Path(__file__).resolve().parents[1]
if str(CLOUD_DIR) not in sys.path:
    sys.path.insert(0, str(CLOUD_DIR))

import app as cloud_app  # noqa: E402


class TestCloudControlPlane(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        cloud_app.CONFIG_PATH = Path(self._tmp.name) / "runtime_config.json"
        cloud_app.RUNTIME_CONFIG.clear()
        cloud_app.RUNTIME_CONFIG.update(cloud_app.DEFAULT_CONFIG)
        cloud_app.STATS.update({
            "requests_today": 0,
            "vision_requests_today": 0,
            "total_tokens_today": 0,
            "last_request_at": None,
            "last_latency_ms": None,
        })
        cloud_app.CLIENT_HITS.clear()

        self._env = mock.patch.dict(os.environ, {
            "SI_API_KEY": "client-secret-123",
            "SI_ADMIN_TOKEN": "admin-secret-999",
        })
        self._env.start()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), cloud_app.CloudControlHandler)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self._env.stop()
        self._tmp.cleanup()

    def _req(self, path: str, method="GET", body=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_health_and_control_html(self):
        code, raw = self._req("/health")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["ok"])

        code, html = self._req("/control")
        self.assertEqual(code, 200)
        self.assertIn("Cloud Run", html)

    def test_admin_auth_required_and_config_persists(self):
        code, _ = self._req("/api/control/status")
        self.assertEqual(code, 401)

        code, raw = self._req("/api/control/status", headers={"X-Admin-Token": "admin-secret-999"})
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])

        code, raw = self._req(
            "/api/control/config",
            method="POST",
            body={"vision_route": "gemini", "daily_request_cap": 50, "temperature": 0.65},
            headers={"X-Admin-Token": "admin-secret-999"},
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["persisted"])
        self.assertEqual(res["status"]["config"]["vision_route"], "gemini")
        self.assertEqual(res["status"]["config"]["daily_request_cap"], 50)
        self.assertTrue(cloud_app.CONFIG_PATH.is_file())

    def test_kill_switch_blocks_chat_and_chat_works_when_unpaused(self):
        # Reject missing API key
        code, _ = self._req("/v1/chat/completions", method="POST", body={"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(code, 401)

        # Pause via control plane
        code, _ = self._req(
            "/api/control/config",
            method="POST",
            body={"service_paused": True},
            headers={"X-Admin-Token": "admin-secret-999"},
        )
        self.assertEqual(code, 200)

        code, raw = self._req(
            "/v1/chat/completions",
            method="POST",
            body={"messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": "Bearer client-secret-123"},
        )
        self.assertEqual(code, 503)
        self.assertIn("暂停", raw)

        # Resume and mock Ollama chat response
        self._req(
            "/api/control/config",
            method="POST",
            body={"service_paused": False},
            headers={"X-Admin-Token": "admin-secret-999"},
        )
        fake_ol = {"message": {"content": "哼，云端在线。"}, "prompt_eval_count": 12, "eval_count": 8}
        with mock.patch.object(cloud_app, "ollama_request", return_value=fake_ol):
            code, raw = self._req(
                "/v1/chat/completions",
                method="POST",
                body={"messages": [{"role": "user", "content": "祀"}]},
                headers={"Authorization": "Bearer client-secret-123"},
            )
        self.assertEqual(code, 200)
        out = json.loads(raw)
        self.assertEqual(out["choices"][0]["message"]["content"], "哼，云端在线。")
        self.assertEqual(cloud_app.STATS["requests_today"], 1)

    def test_vision_routes_to_gemini_when_configured(self):
        self._req(
            "/api/control/config",
            method="POST",
            body={"vision_route": "gemini"},
            headers={"X-Admin-Token": "admin-secret-999"},
        )
        fake_gem = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "看到图片了"}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 42},
        }
        img_msg = [{"role": "user", "content": [{"type": "text", "text": "看图"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]}]
        with mock.patch.object(cloud_app, "call_gemini_vision", return_value=fake_gem) as m_gem:
            code, raw = self._req(
                "/v1/chat/completions",
                method="POST",
                body={"messages": img_msg},
                headers={"Authorization": "Bearer client-secret-123"},
            )
        self.assertEqual(code, 200)
        m_gem.assert_called_once()
        self.assertEqual(json.loads(raw)["choices"][0]["message"]["content"], "看到图片了")

    def test_ollama_request_surfaces_http_error_body(self):
        err = urllib.error.HTTPError(
            url="http://127.0.0.1:11434/api/chat",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=io.BytesIO(b'{"error":"model \'si-vl-v6\' not found"}'),
        )
        with mock.patch.object(urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as ctx:
                cloud_app.ollama_request("/api/chat", {"model": "si-vl-v6"})
        self.assertIn("Ollama HTTP 404", str(ctx.exception))
        self.assertIn("si-vl-v6", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
