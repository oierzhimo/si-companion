"""Si Cloud Gateway — OpenAI-Compatible Qwen Proxy + Backend Control Plane for Google Cloud Run.

Runs alongside local `ollama serve` (127.0.0.1:11434) inside Cloud Run (L4 GPU or Pure CPU):
- Mounts fine-tuned GGUF weights via GCS FUSE at /models (zero bloated Docker images)
- Exposes OpenAI-compatible /v1/models & /v1/chat/completions protected by SI_API_KEY
- Smart vision routing: local `si-vl-v6` on L4 GPU OR Gemini API fallback on Pure CPU
- Authenticated Backend Control Panel (/control + /api/control/*) protected by SI_ADMIN_TOKEN:
  * Live GPU/CPU/VRAM/RAM/Ollama ps telemetry & estimated cost monitor
  * One-click Warmup / Unload / Emergency Kill-Switch / Daily Request Cap / Live Speed Test
  * Persists runtime config on /models/runtime_config.json (survives scale-to-zero!)
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
import datetime as dt
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

APP_DIR = Path(__file__).resolve().parent
CONTROL_HTML = APP_DIR / "control.html"

OLLAMA_HOST = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434").rstrip("/")
MODELS_DIR = Path(os.environ.get("SI_MODELS_DIR", "/models"))
CONFIG_PATH = Path(os.environ.get("SI_CONFIG_PATH", str(MODELS_DIR / "runtime_config.json")))
DEFAULT_LANG_MODEL = os.environ.get("SI_LANG_MODEL", "si-lang-v8")
DEFAULT_VL_MODEL = os.environ.get("SI_VL_MODEL", "si-vl-v6")
DEFAULT_GEMINI_MODEL = os.environ.get("SI_GEMINI_VISION_MODEL", "gemini-2.5-flash")

START_TIME = time.time()
LOCK = threading.Lock()
CLIENT_HITS: dict[str, deque[float]] = defaultdict(deque)

DEFAULT_CONFIG = {
    "service_paused": False,
    "active_lang_model": DEFAULT_LANG_MODEL,
    "active_vl_model": DEFAULT_VL_MODEL,
    "vision_route": os.environ.get("SI_VISION_ROUTE", "auto"),  # auto | local_vl | gemini
    "temperature": 0.5,
    "top_p": 0.9,
    "num_ctx": 8192,
    "num_predict": 1024,
    "keep_alive": os.environ.get("SI_KEEP_ALIVE", "5m"),
    "daily_request_cap": int(os.environ.get("SI_DAILY_CAP", "300")),
    "rate_limit_rpm": int(os.environ.get("SI_RATE_LIMIT_RPM", "20")),
    "system_prompt_override": "",
}

STATS = {
    "day": dt.date.today().isoformat(),
    "requests_today": 0,
    "vision_requests_today": 0,
    "total_tokens_today": 0,
    "last_request_at": None,
    "last_latency_ms": None,
}


def _secret_eq(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in DEFAULT_CONFIG:
                    if k in raw:
                        cfg[k] = raw[k]
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> bool:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


RUNTIME_CONFIG = load_config()


def detect_gpu() -> dict:
    if not shutil.which("nvidia-smi"):
        return {"has_gpu": False, "name": "Pure CPU", "vram_used_mb": 0, "vram_total_mb": 0, "util_pct": 0}
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
        ).strip()
        if out:
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            return {
                "has_gpu": True,
                "name": parts[0],
                "vram_used_mb": int(float(parts[1])),
                "vram_total_mb": int(float(parts[2])),
                "util_pct": int(float(parts[3])),
            }
    except Exception:
        pass
    return {"has_gpu": False, "name": "Pure CPU", "vram_used_mb": 0, "vram_total_mb": 0, "util_pct": 0}


def detect_ram() -> dict:
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            vals = {}
            for line in meminfo.read_text().splitlines():
                k, v = line.split(":", 1)
                vals[k.strip()] = int(v.strip().split()[0])
            total_mb = vals.get("MemTotal", 0) // 1024
            avail_mb = vals.get("MemAvailable", 0) // 1024
            return {"ram_used_mb": max(0, total_mb - avail_mb), "ram_total_mb": total_mb}
    except Exception:
        pass
    return {"ram_used_mb": 0, "ram_total_mb": 0}


def ollama_request(path: str, payload: dict | None = None, timeout: int = 120) -> dict:
    url = f"{OLLAMA_HOST}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()[:500]
        except Exception:
            detail = ""
        raise RuntimeError(f"Ollama HTTP {exc.code}: {detail or exc.reason}") from exc


def ollama_status() -> dict:
    res = {"reachable": False, "installed": [], "loaded": []}
    try:
        tags = ollama_request("/api/tags", None, timeout=4)
        res["reachable"] = True
        res["installed"] = [
            {"name": m.get("name"), "size_mb": round((m.get("size") or 0) / (1024 * 1024), 1)}
            for m in tags.get("models", [])
        ]
    except Exception as exc:
        res["error"] = str(exc)
        return res
    try:
        ps = ollama_request("/api/ps", None, timeout=4)
        res["loaded"] = [
            {
                "name": m.get("name"),
                "size_vram_mb": round((m.get("size_vram") or 0) / (1024 * 1024), 1),
                "size_mb": round((m.get("size") or 0) / (1024 * 1024), 1),
                "expires_at": m.get("expires_at", ""),
            }
            for m in ps.get("models", [])
        ]
    except Exception:
        pass
    return res


def has_images(messages: list[dict]) -> bool:
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and part.get("type") in ("image_url", "input_image"):
                    return True
        if m.get("images"):
            return True
    return False


def call_gemini_vision(messages: list[dict], cfg: dict) -> dict:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("未配置 GEMINI_API_KEY，无法使用 Gemini 视觉路由。")
    contents = []
    sys_texts = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            if isinstance(content, str) and content.strip():
                sys_texts.append(content.strip())
            continue
        g_role = "model" if role == "assistant" else "user"
        parts = []
        if isinstance(content, str):
            parts.append({"text": content})
        elif isinstance(content, list):
            for p in content:
                if not isinstance(p, dict):
                    continue
                if p.get("type") == "text":
                    parts.append({"text": str(p.get("text", ""))})
                elif p.get("type") == "image_url":
                    url = p.get("image_url", {}).get("url", "") if isinstance(p.get("image_url"), dict) else str(p.get("image_url", ""))
                    if url.startswith("data:") and ";base64," in url:
                        head, b64 = url.split(";base64,", 1)
                        mime = head[5:] or "image/png"
                        parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        if parts:
            contents.append({"role": g_role, "parts": parts})

    payload: dict = {
        "contents": contents,
        "generationConfig": {
            "temperature": float(cfg.get("temperature", 0.5)),
            "topP": float(cfg.get("top_p", 0.9)),
            "maxOutputTokens": int(cfg.get("num_predict", 1024)),
        },
    }
    if sys_texts:
        payload["systemInstruction"] = {"parts": [{"text": "\n".join(sys_texts)}]}

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{DEFAULT_GEMINI_MODEL}:generateContent?key={key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    text_out = ""
    for cand in body.get("candidates", []):
        for p in cand.get("content", {}).get("parts", []):
            if "text" in p:
                text_out += p["text"]
    usage = body.get("usageMetadata", {})
    return {
        "id": f"chatcmpl-si-gem-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": DEFAULT_GEMINI_MODEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text_out}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": int(usage.get("promptTokenCount", 0) or 0),
            "completion_tokens": int(usage.get("candidatesTokenCount", 0) or 0),
            "total_tokens": int(usage.get("totalTokenCount", 0) or 0),
        },
    }


def call_ollama_openai(messages: list[dict], model_name: str, cfg: dict) -> dict:
    # Convert OpenAI multimodal parts into Ollama /api/chat format
    ol_msgs = []
    if cfg.get("system_prompt_override"):
        ol_msgs.append({"role": "system", "content": str(cfg["system_prompt_override"])})
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        images = list(m.get("images") or [])
        if isinstance(content, list):
            texts = []
            for p in content:
                if not isinstance(p, dict):
                    continue
                if p.get("type") == "text":
                    texts.append(str(p.get("text", "")))
                elif p.get("type") == "image_url":
                    u = p.get("image_url", {}).get("url", "") if isinstance(p.get("image_url"), dict) else str(p.get("image_url", ""))
                    if ";base64," in u:
                        images.append(u.split(";base64,", 1)[1])
            text_val = "\n".join(texts)
        else:
            text_val = str(content)
        item = {"role": role, "content": text_val}
        if images:
            item["images"] = images
        ol_msgs.append(item)

    payload = {
        "model": model_name,
        "messages": ol_msgs,
        "stream": False,
        "keep_alive": cfg.get("keep_alive", "5m"),
        "options": {
            "temperature": float(cfg.get("temperature", 0.5)),
            "top_p": float(cfg.get("top_p", 0.9)),
            "num_ctx": int(cfg.get("num_ctx", 8192)),
            "num_predict": int(cfg.get("num_predict", 1024)),
        },
    }
    res = ollama_request("/api/chat", payload, timeout=240)
    reply_text = (res.get("message") or {}).get("content", "")
    p_tok = int(res.get("prompt_eval_count", 0) or 0)
    c_tok = int(res.get("eval_count", 0) or 0)
    return {
        "id": f"chatcmpl-si-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_name,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": reply_text}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            "total_tokens": p_tok + c_tok,
        },
    }


def _bump_daily_stats(is_vision: bool, tokens: int, latency_ms: int) -> None:
    today = dt.date.today().isoformat()
    with LOCK:
        if STATS["day"] != today:
            STATS["day"] = today
            STATS["requests_today"] = 0
            STATS["vision_requests_today"] = 0
            STATS["total_tokens_today"] = 0
        STATS["requests_today"] += 1
        if is_vision:
            STATS["vision_requests_today"] += 1
        STATS["total_tokens_today"] += max(0, int(tokens))
        STATS["last_request_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        STATS["last_latency_ms"] = latency_ms


def _check_limits(client_ip: str, cfg: dict) -> str | None:
    if cfg.get("service_paused"):
        return "服务已由管理员在后台暂停（Kill-Switch 开启）。"
    today = dt.date.today().isoformat()
    with LOCK:
        if STATS["day"] != today:
            STATS["day"] = today
            STATS["requests_today"] = 0
            STATS["vision_requests_today"] = 0
            STATS["total_tokens_today"] = 0
        cap = int(cfg.get("daily_request_cap", 300))
        if cap > 0 and STATS["requests_today"] >= cap:
            return f"已达到今日请求上限（{cap} 次），请明日再试或在后台调高上限。"
        rpm = max(1, int(cfg.get("rate_limit_rpm", 20)))
        now = time.monotonic()
        dq = CLIENT_HITS[client_ip]
        while dq and now - dq[0] > 60.0:
            dq.popleft()
        if len(dq) >= rpm:
            return f"请求过于频繁（上限 {rpm} 次/分钟），请稍候重试。"
        dq.append(now)
    return None


def build_control_status() -> dict:
    gpu = detect_gpu()
    ram = detect_ram()
    ol = ollama_status()
    uptime_s = int(time.time() - START_TIME)
    # Approximate Cloud Run cost rate: L4 (~$1.20/hr) vs Pure CPU 8vCPU/8Gi (~$0.28/hr active)
    hourly_rate = 1.25 if gpu["has_gpu"] else 0.25
    est_session_usd = round((uptime_s / 3600.0) * hourly_rate, 4)
    with LOCK:
        cfg_copy = dict(RUNTIME_CONFIG)
        stats_copy = dict(STATS)
    effective_vision = cfg_copy["vision_route"]
    if effective_vision == "auto":
        effective_vision = "local_vl" if gpu["has_gpu"] else "gemini"
    return {
        "ok": True,
        "uptime_s": uptime_s,
        "mode": "L4 GPU" if gpu["has_gpu"] else "Pure CPU",
        "gpu": gpu,
        "ram": ram,
        "ollama": ol,
        "effective_vision_route": effective_vision,
        "gemini_key_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "est_instance_usd": est_session_usd,
        "est_hourly_usd": hourly_rate,
        "config": cfg_copy,
        "stats": stats_copy,
    }


class CloudControlHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stdout.write("[si-cloud] " + (fmt % args) + "\n")
        sys.stdout.flush()

    def _send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self, max_bytes: int = 12 * 1024 * 1024) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if n <= 0:
            return {}
        if n > max_bytes:
            raise ValueError("Payload too large")
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def _bearer(self) -> str:
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return self.headers.get("X-Admin-Token", "").strip()

    def _require_admin(self) -> bool:
        expected = os.environ.get("SI_ADMIN_TOKEN", "").strip()
        if not expected:
            return True  # Local dev mode without token
        if _secret_eq(self._bearer(), expected):
            return True
        self._send_json(401, {"ok": False, "error": "管理员鉴权失败（请提供有效的 SI_ADMIN_TOKEN）。"})
        return False

    def _require_api_key(self) -> bool:
        expected = os.environ.get("SI_API_KEY", "").strip()
        if not expected:
            return True
        tok = self._bearer()
        admin = os.environ.get("SI_ADMIN_TOKEN", "").strip()
        if _secret_eq(tok, expected) or (admin and _secret_eq(tok, admin)):
            return True
        self._send_json(401, {"ok": False, "error": "API Key 无效。"})
        return False

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/api/health"):
            self._send_json(200, {"ok": True, "uptime_s": int(time.time() - START_TIME), "paused": RUNTIME_CONFIG["service_paused"]})
            return

        if path in ("/", "/control", "/control.html"):
            if CONTROL_HTML.is_file():
                data = CONTROL_HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self._send_json(404, {"error": "control.html missing"})
            return

        if path == "/api/control/status":
            if not self._require_admin():
                return
            self._send_json(200, build_control_status())
            return

        if path == "/v1/models":
            if not self._require_api_key():
                return
            models = [
                {"id": RUNTIME_CONFIG["active_lang_model"], "object": "model", "owned_by": "si-accompany"},
                {"id": RUNTIME_CONFIG["active_vl_model"], "object": "model", "owned_by": "si-accompany"},
            ]
            self._send_json(200, {"object": "list", "data": models})
            return

        self._send_json(404, {"ok": False, "error": "Not Found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"无效 JSON: {exc}"})
            return

        # --- Admin Control Endpoints ---
        if path == "/api/control/config":
            if not self._require_admin():
                return
            with LOCK:
                for k, default_val in DEFAULT_CONFIG.items():
                    if k in body:
                        if isinstance(default_val, bool):
                            RUNTIME_CONFIG[k] = bool(body[k])
                        elif isinstance(default_val, int):
                            RUNTIME_CONFIG[k] = int(body[k])
                        elif isinstance(default_val, float):
                            RUNTIME_CONFIG[k] = float(body[k])
                        else:
                            RUNTIME_CONFIG[k] = str(body[k])
                persisted = save_config(RUNTIME_CONFIG)
            self._send_json(200, {"ok": True, "persisted": persisted, "status": build_control_status()})
            return

        if path == "/api/control/warmup":
            if not self._require_admin():
                return
            target = str(body.get("model") or RUNTIME_CONFIG["active_lang_model"])
            t0 = time.monotonic()
            try:
                ollama_request("/api/generate", {"model": target, "prompt": "", "keep_alive": RUNTIME_CONFIG["keep_alive"]}, timeout=120)
                ms = round((time.monotonic() - t0) * 1000)
                self._send_json(200, {"ok": True, "model": target, "warmup_ms": ms, "status": build_control_status()})
            except Exception as exc:
                self._send_json(502, {"ok": False, "error": f"预热失败: {exc}"})
            return

        if path == "/api/control/unload":
            if not self._require_admin():
                return
            target = str(body.get("model") or "")
            unloaded = []
            try:
                models = [target] if target else [m["name"] for m in ollama_status().get("loaded", [])]
                for name in models:
                    if name:
                        ollama_request("/api/generate", {"model": name, "prompt": "", "keep_alive": 0}, timeout=30)
                        unloaded.append(name)
                self._send_json(200, {"ok": True, "unloaded": unloaded, "status": build_control_status()})
            except Exception as exc:
                self._send_json(502, {"ok": False, "error": f"卸载失败: {exc}"})
            return

        if path == "/api/control/reset-counters":
            if not self._require_admin():
                return
            with LOCK:
                STATS["requests_today"] = 0
                STATS["vision_requests_today"] = 0
                STATS["total_tokens_today"] = 0
            self._send_json(200, {"ok": True, "status": build_control_status()})
            return

        if path == "/api/control/test":
            if not self._require_admin():
                return
            msg = str(body.get("message") or "祀，汇报一下当前云端状态。").strip()
            t0 = time.monotonic()
            try:
                resp = call_ollama_openai([{"role": "user", "content": msg}], RUNTIME_CONFIG["active_lang_model"], RUNTIME_CONFIG)
                ms = round((time.monotonic() - t0) * 1000)
                reply = resp["choices"][0]["message"]["content"]
                toks = resp["usage"]["completion_tokens"]
                tps = round(toks / max(0.05, ms / 1000.0), 1)
                self._send_json(200, {"ok": True, "reply": reply, "latency_ms": ms, "tokens": toks, "tok_per_s": tps})
            except Exception as exc:
                self._send_json(502, {"ok": False, "error": str(exc)})
            return

        # --- OpenAI-Compatible Chat Completions ---
        if path in ("/v1/chat/completions", "/api/chat"):
            if not self._require_api_key():
                return
            client_ip = self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or self.client_address[0]
            with LOCK:
                cfg = dict(RUNTIME_CONFIG)
            err = _check_limits(client_ip, cfg)
            if err:
                self._send_json(429 if "频繁" in err or "上限" in err else 503, {"error": {"message": err}})
                return

            messages = body.get("messages")
            if not messages and body.get("message"):
                messages = [{"role": "user", "content": str(body["message"])}]
            if not isinstance(messages, list) or not messages:
                self._send_json(400, {"error": {"message": "messages 不能为空"}})
                return

            is_vis = has_images(messages)
            t0 = time.monotonic()
            try:
                if is_vis:
                    route = cfg["vision_route"]
                    if route == "auto":
                        route = "local_vl" if detect_gpu()["has_gpu"] else "gemini"
                    if route == "gemini":
                        resp = call_gemini_vision(messages, cfg)
                    else:
                        resp = call_ollama_openai(messages, cfg["active_vl_model"], cfg)
                else:
                    req_model = str(body.get("model") or cfg["active_lang_model"])
                    # Map common alias names to our active fine-tuned model
                    if req_model in ("si-qwen2.5-3b-lang-lora:latest", "si-lang", "default", ""):
                        req_model = cfg["active_lang_model"]
                    resp = call_ollama_openai(messages, req_model, cfg)
                ms = round((time.monotonic() - t0) * 1000)
                _bump_daily_stats(is_vis, resp.get("usage", {}).get("total_tokens", 0), ms)
                self._send_json(200, resp)
            except Exception as exc:
                self._send_json(502, {"error": {"message": f"推理调用失败: {exc}"}})
            return

        self._send_json(404, {"ok": False, "error": "未知接口"})


def main() -> int:
    ap = argparse.ArgumentParser(description="Si Cloud Run Gateway & Control Plane")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    args = ap.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), CloudControlHandler)
    print(f"[si-cloud] Gateway & Control Panel listening on http://{args.host}:{args.port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
