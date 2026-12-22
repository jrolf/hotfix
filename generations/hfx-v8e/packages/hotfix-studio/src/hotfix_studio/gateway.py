"""Loopback LLM telemetry gateway and SSE EventBus for Hotfix Studio.

``LoopbackTelemetryGateway`` is a self-contained ThreadingHTTPServer proxy on 127.0.0.1:0
that forwards /v1/chat/completions (plus lightweight /v1/responses and /v1/messages stubs),
tracks token usage and USD cost, enforces optional turn/token/cost budgets (HTTP 429), and
publishes redacted ``llm_telemetry`` / ``llm_error`` events onto ``EventBus``.
"""

import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hotfix_harness.sovereignty import redact_object


class EventBus:
    """Thread-safe publish/subscribe hub backing GET /api/events SSE streams."""

    def __init__(self, max_history=200):
        self._lock = threading.Lock()
        self._subscribers = []
        self._history = []
        self._max_history = int(max_history)
        self._seq = 0

    def publish(self, event_type, payload):
        """Broadcast one structured event dict to all connected SSE clients."""
        safe_payload = redact_object(payload if isinstance(payload, dict) else {"value": payload})
        with self._lock:
            self._seq += 1
            event = {
                "seq": self._seq,
                "type": str(event_type or "event"),
                "ts": time.time(),
                "data": safe_payload,
            }
            self._history.append(event)
            if len(self._history) > self._max_history:
                self._history = self._history[-self._max_history :]
            subs = list(self._subscribers)
        for q in subs:
            q.append(event)
        return event

    def subscribe(self):
        sub = _EventQueue()
        with self._lock:
            self._subscribers.append(sub)
        return sub

    def unsubscribe(self, sub):
        with self._lock:
            if sub in self._subscribers:
                self._subscribers.remove(sub)

    def recent(self, limit=60):
        with self._lock:
            return list(self._history[-int(limit) :])


class _EventQueue:
    def __init__(self):
        self._cond = threading.Condition()
        self._items = []

    def append(self, item):
        with self._cond:
            self._items.append(item)
            if len(self._items) > 500:
                self._items = self._items[-500:]
            self._cond.notify_all()

    def pop(self, timeout_sec=15.0):
        with self._cond:
            if not self._items:
                self._cond.wait(timeout=timeout_sec)
            if not self._items:
                return None
            return self._items.pop(0)


def extract_usage_counts(payload_obj):
    """Return (prompt_tokens, completion_tokens, cached_tokens, wire_cost_usd)."""
    if not isinstance(payload_obj, dict):
        return (0, 0, 0, 0.0)
    usage = payload_obj.get("usage")
    if not isinstance(usage, dict):
        resp_inner = payload_obj.get("response")
        if isinstance(resp_inner, dict):
            usage = resp_inner.get("usage")
    if not isinstance(usage, dict):
        return (0, 0, 0, 0.0)
    prompt_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    comp_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached_tok = int(
        usage.get("cached_tokens")
        or (details.get("cached_tokens") if isinstance(details, dict) else 0)
        or 0
    )
    wire_cost = float(usage.get("cost") or 0.0)
    return (max(0, prompt_tok), max(0, comp_tok), max(0, cached_tok), max(0.0, wire_cost))


def estimate_cost_usd(prompt_tokens, completion_tokens, cached_tokens, pricing_per_m):
    if not isinstance(pricing_per_m, dict):
        return 0.0
    in_rate = float(pricing_per_m.get("input") or 0.0)
    out_rate = float(pricing_per_m.get("output") or 0.0)
    cache_rate = float(pricing_per_m.get("cacheRead") or in_rate)
    uncached_in = max(0, int(prompt_tokens) - int(cached_tokens))
    usd = (
        (uncached_in * in_rate)
        + (int(cached_tokens) * cache_rate)
        + (int(completion_tokens) * out_rate)
    ) / 1_000_000.0
    return round(usd, 6)


class LoopbackTelemetryGateway:
    """Localhost OpenAI-compatible proxy with live telemetry and budget guards."""

    def __init__(
        self,
        upstream_base_url,
        upstream_api_key,
        default_model="",
        openrouter_routing=None,
        pricing_per_m=None,
        max_turns=0,
        max_total_tokens=0,
        max_cost_usd=0.0,
        request_timeout_sec=180,
        event_bus=None,
        run_id="",
        endpoint_id="openrouter",
    ):
        self.upstream_base_url = str(upstream_base_url).rstrip("/")
        self.upstream_api_key = str(upstream_api_key or "")
        self.default_model = str(default_model or "")
        self.openrouter_routing = dict(openrouter_routing) if isinstance(openrouter_routing, dict) else None
        self.pricing_per_m = dict(pricing_per_m) if isinstance(pricing_per_m, dict) else None
        self.max_turns = int(max_turns or 0)
        self.max_total_tokens = int(max_total_tokens or 0)
        self.max_cost_usd = float(max_cost_usd or 0.0)
        self.request_timeout_sec = int(request_timeout_sec or 180)
        self.proxy_token = "hfx-proxy-" + secrets.token_hex(12)
        self._event_bus = event_bus
        self._run_id = str(run_id or "")
        self._endpoint_id = str(endpoint_id or "openrouter")
        self._lock = threading.Lock()
        self._stats = {
            "turns": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "total_tokens": 0,
            "peak_turn_tokens": 0,
            "llm_wall_time_s": 0.0,
            "wire_cost_usd": 0.0,
            "http_errors": 0,
            "budget_exceeded": False,
            "budget_stop_reason": "",
            "models_seen": [],
            "finish_reasons": {},
            "last_finish_reason": "",
            "turn_ledger": [],
        }
        self._server = None
        self._thread = None

    def start(self):
        proxy_ref = self

        class _ProxyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def _send_json(self, status_code, payload):
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)
                self.wfile.flush()

            def _check_auth(self):
                auth = self.headers.get("Authorization") or ""
                api_key_hdr = self.headers.get("x-api-key") or ""
                if self.path.endswith("/health"):
                    return True
                if proxy_ref.proxy_token in auth or proxy_ref.proxy_token == api_key_hdr:
                    return True
                self._send_json(
                    401,
                    {"error": {"message": "Invalid Hotfix telemetry proxy token.", "type": "auth_error"}},
                )
                return False

            def _normalize_upstream_url(self):
                rel = self.path
                if rel.startswith("/v1/"):
                    rel = rel[3:]
                elif rel == "/v1":
                    rel = ""
                if not rel.startswith("/"):
                    rel = "/" + rel
                return proxy_ref.upstream_base_url + rel

            def do_GET(self):
                clean_path = self.path.split("?", 1)[0].rstrip("/") or "/"
                if clean_path in ("/health", "/v1/health"):
                    self._send_json(200, {"status": "ok", "proxy": "hotfix-studio"})
                    return
                if not self._check_auth():
                    return
                if clean_path in ("/models", "/v1/models"):
                    mid = proxy_ref.default_model or "default"
                    self._send_json(
                        200,
                        {"object": "list", "data": [{"id": mid, "object": "model", "owned_by": "hotfix-studio"}]},
                    )
                    return
                target_url = self._normalize_upstream_url()
                req = urllib.request.Request(
                    target_url,
                    headers={
                        "Authorization": "Bearer " + proxy_ref.upstream_api_key,
                        "Accept": "application/json",
                        "User-Agent": "Hotfix-Studio-Proxy/1.0",
                    },
                    method="GET",
                )
                try:
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        body = resp.read()
                        self.send_response(resp.status)
                        self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.wfile.write(body)
                except urllib.error.HTTPError as exc:
                    err_body = exc.read()
                    self.send_response(exc.code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err_body)))
                    self.end_headers()
                    self.wfile.write(err_body)

            def _build_upstream_headers(self):
                up_headers = {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + proxy_ref.upstream_api_key,
                    "User-Agent": "Hotfix-Studio-Proxy/1.0",
                }
                if "openrouter.ai" in proxy_ref.upstream_base_url:
                    up_headers["HTTP-Referer"] = "https://hotfix-studio.local"
                    up_headers["X-Title"] = "Hotfix-Studio"
                return up_headers

            def do_POST(self):
                if not self._check_auth():
                    return
                clean_path = self.path.split("?", 1)[0].rstrip("/") or "/"
                budget_err = proxy_ref._check_budget_gate()
                if budget_err:
                    self._send_json(
                        429,
                        {"error": {"message": budget_err, "type": "budget_exceeded", "code": "budget_exceeded"}},
                    )
                    return

                content_len = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
                is_streaming_req = False
                req_model = ""
                body_json = None
                try:
                    body_json = json.loads(raw_body.decode("utf-8", errors="replace"))
                except ValueError:
                    body_json = None

                # Bridge /v1/responses and /v1/messages to chat/completions for task harnesses.
                if isinstance(body_json, dict) and clean_path in (
                    "/responses",
                    "/v1/responses",
                    "/messages",
                    "/v1/messages",
                ):
                    messages = body_json.get("messages") or body_json.get("input") or []
                    if not messages and body_json.get("input"):
                        messages = [{"role": "user", "content": str(body_json.get("input"))}]
                    chat_body = {
                        "model": body_json.get("model") or proxy_ref.default_model,
                        "messages": messages if isinstance(messages, list) else [{"role": "user", "content": str(messages)}],
                        "stream": bool(body_json.get("stream")),
                    }
                    body_json = chat_body
                    clean_path = "/chat/completions"
                    raw_body = json.dumps(body_json).encode("utf-8")

                if isinstance(body_json, dict):
                    req_model = str(body_json.get("model") or proxy_ref.default_model or "")
                    if req_model:
                        body_json["model"] = req_model
                    is_streaming_req = bool(body_json.get("stream"))
                    if is_streaming_req and "completions" in clean_path:
                        stream_opts = dict(body_json.get("stream_options") or {})
                        stream_opts["include_usage"] = True
                        body_json["stream_options"] = stream_opts
                    if proxy_ref.openrouter_routing and "provider" not in body_json:
                        body_json["provider"] = dict(proxy_ref.openrouter_routing)
                    raw_body = json.dumps(body_json).encode("utf-8")

                target_url = self._normalize_upstream_url()
                up_req = urllib.request.Request(
                    target_url,
                    data=raw_body,
                    headers=self._build_upstream_headers(),
                    method="POST",
                )
                t0 = time.monotonic()
                try:
                    with urllib.request.urlopen(up_req, timeout=proxy_ref.request_timeout_sec) as resp:
                        ctype = resp.headers.get("Content-Type") or "application/json"
                        if is_streaming_req or "text/event-stream" in ctype.lower():
                            self.send_response(resp.status)
                            self.send_header("Content-Type", ctype)
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            p_tok = c_tok = cache_tok = 0
                            w_cost = 0.0
                            stream_finish = ""
                            stream_tc_indices = set()
                            while True:
                                line_bytes = resp.readline()
                                if not line_bytes:
                                    break
                                self.wfile.write(line_bytes)
                                self.wfile.flush()
                                line_str = line_bytes.decode("utf-8", errors="replace").strip()
                                if line_str.startswith("data:"):
                                    data_part = line_str[5:].strip()
                                    if data_part and data_part != "[DONE]":
                                        try:
                                            chunk_obj = json.loads(data_part)
                                            cp, cc, ccache, cw = extract_usage_counts(chunk_obj)
                                            if cp or cc or ccache or cw:
                                                p_tok = max(p_tok, cp)
                                                c_tok = max(c_tok, cc)
                                                cache_tok = max(cache_tok, ccache)
                                                w_cost = max(w_cost, cw)
                                            choices = chunk_obj.get("choices") or []
                                            if choices and isinstance(choices[0], dict):
                                                fr = choices[0].get("finish_reason")
                                                if fr:
                                                    stream_finish = str(fr)
                                                delta_obj = choices[0].get("delta") or {}
                                                for idx_tc, tc_item in enumerate(delta_obj.get("tool_calls") or []):
                                                    if isinstance(tc_item, dict):
                                                        stream_tc_indices.add(tc_item.get("index", idx_tc))
                                        except ValueError:
                                            pass
                            elapsed = time.monotonic() - t0
                            proxy_ref._record_turn(
                                p_tok,
                                c_tok,
                                cache_tok,
                                w_cost,
                                elapsed,
                                req_model,
                                finish_reason=stream_finish,
                                resp_tool_calls=len(stream_tc_indices),
                                endpoint=clean_path,
                            )
                        else:
                            resp_bytes = resp.read()
                            elapsed = time.monotonic() - t0
                            f_reason = ""
                            tc_count = 0
                            p_tok = c_tok = cache_tok = 0
                            w_cost = 0.0
                            try:
                                resp_obj = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                                p_tok, c_tok, cache_tok, w_cost = extract_usage_counts(resp_obj)
                                ch_list = resp_obj.get("choices") or []
                                if ch_list and isinstance(ch_list[0], dict):
                                    f_reason = str(ch_list[0].get("finish_reason") or "")
                                    msg0 = ch_list[0].get("message") or {}
                                    if isinstance(msg0, dict):
                                        tc_count = len(msg0.get("tool_calls") or [])
                            except ValueError:
                                resp_obj = {}
                            proxy_ref._record_turn(
                                p_tok,
                                c_tok,
                                cache_tok,
                                w_cost,
                                elapsed,
                                req_model,
                                finish_reason=f_reason,
                                resp_tool_calls=tc_count,
                                endpoint=clean_path,
                            )
                            self.send_response(resp.status)
                            self.send_header("Content-Type", ctype)
                            self.send_header("Content-Length", str(len(resp_bytes)))
                            self.send_header("Connection", "close")
                            self.end_headers()
                            self.wfile.write(resp_bytes)
                except urllib.error.HTTPError as exc:
                    err_bytes = exc.read()
                    err_msg = err_bytes.decode("utf-8", errors="replace")[:800]
                    proxy_ref._record_error(status_code=exc.code, endpoint=clean_path, detail=err_msg)
                    self._send_json(exc.code, {"error": {"message": err_msg, "type": "upstream_error"}})
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as exc:
                    proxy_ref._record_error(status_code=502, endpoint=clean_path, detail=str(exc))
                    self._send_json(502, {"error": {"message": str(exc), "type": "proxy_error"}})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _ProxyHandler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    @property
    def base_url(self):
        if self._server is None:
            raise RuntimeError("LoopbackTelemetryGateway has not been started yet.")
        host, port = self._server.server_address
        return "http://%s:%d/v1" % (host, port)

    def _check_budget_gate(self):
        with self._lock:
            if self.max_turns > 0 and self._stats["turns"] >= self.max_turns:
                reason = "Hotfix Studio max_turns ceiling reached (%d/%d)." % (
                    self._stats["turns"],
                    self.max_turns,
                )
                self._stats["budget_exceeded"] = True
                self._stats["budget_stop_reason"] = reason
                return reason
            if self.max_total_tokens > 0 and self._stats["total_tokens"] >= self.max_total_tokens:
                reason = "Hotfix Studio max_total_tokens ceiling reached (%d/%d)." % (
                    self._stats["total_tokens"],
                    self.max_total_tokens,
                )
                self._stats["budget_exceeded"] = True
                self._stats["budget_stop_reason"] = reason
                return reason
            saved_cost = self._stats["wire_cost_usd"]
            if self.max_cost_usd > 0 and saved_cost >= self.max_cost_usd:
                reason = "Hotfix Studio max_cost_usd ceiling reached (%.4f/%.4f USD)." % (
                    saved_cost,
                    self.max_cost_usd,
                )
                self._stats["budget_exceeded"] = True
                self._stats["budget_stop_reason"] = reason
                return reason
            return ""

    def _record_turn(
        self,
        prompt_tok,
        completion_tok,
        cached_tok,
        wire_cost,
        elapsed_s,
        model_name,
        finish_reason="",
        resp_tool_calls=0,
        endpoint="",
    ):
        with self._lock:
            self._stats["turns"] += 1
            turn_idx = self._stats["turns"]
            self._stats["prompt_tokens"] += int(prompt_tok)
            self._stats["completion_tokens"] += int(completion_tok)
            self._stats["cached_tokens"] += int(cached_tok)
            turn_total = int(prompt_tok) + int(completion_tok)
            self._stats["total_tokens"] += turn_total
            if turn_total > self._stats["peak_turn_tokens"]:
                self._stats["peak_turn_tokens"] = turn_total
            self._stats["llm_wall_time_s"] = round(self._stats["llm_wall_time_s"] + float(elapsed_s), 4)
            added_cost = float(wire_cost or 0.0)
            if added_cost <= 0 and self.pricing_per_m:
                added_cost = estimate_cost_usd(
                    prompt_tok,
                    completion_tok,
                    cached_tok,
                    self.pricing_per_m,
                )
            self._stats["wire_cost_usd"] = round(self._stats["wire_cost_usd"] + added_cost, 6)
            if model_name and model_name not in self._stats["models_seen"]:
                self._stats["models_seen"].append(model_name)
            fr_clean = str(finish_reason or "unknown")
            self._stats["finish_reasons"][fr_clean] = self._stats["finish_reasons"].get(fr_clean, 0) + 1
            self._stats["last_finish_reason"] = fr_clean
            if len(self._stats["turn_ledger"]) < 80:
                self._stats["turn_ledger"].append(
                    {
                        "turn": turn_idx,
                        "endpoint": str(endpoint or ""),
                        "prompt_tokens": int(prompt_tok),
                        "completion_tokens": int(completion_tok),
                        "cached_tokens": int(cached_tok),
                        "finish_reason": fr_clean,
                        "tool_calls_count": int(resp_tool_calls or 0),
                        "elapsed_s": round(float(elapsed_s), 3),
                    }
                )
        if self._event_bus is not None:
            saved = self.record()
            self._event_bus.publish(
                "llm_telemetry",
                {
                    "run_id": self._run_id,
                    "endpoint_id": self._endpoint_id,
                    "model": model_name or self.default_model,
                    "wire_endpoint": endpoint,
                    "turn_prompt_tokens": int(prompt_tok),
                    "turn_completion_tokens": int(completion_tok),
                    "turn_cached_tokens": int(cached_tok),
                    "turn_elapsed_s": round(float(elapsed_s), 3),
                    "finish_reason": str(finish_reason or "unknown"),
                    "tool_calls_count": int(resp_tool_calls or 0),
                    "totals": saved,
                },
            )

    def _record_error(self, status_code=0, endpoint="", detail=""):
        with self._lock:
            self._stats["http_errors"] += 1
        if self._event_bus is not None:
            self._event_bus.publish(
                "llm_error",
                {
                    "run_id": self._run_id,
                    "endpoint_id": self._endpoint_id,
                    "status_code": int(status_code or 0),
                    "wire_endpoint": str(endpoint or ""),
                    "detail": str(detail or "")[:300],
                },
            )

    def record(self):
        with self._lock:
            data = dict(self._stats)
            data["models_seen"] = list(self._stats["models_seen"])
            data["finish_reasons"] = dict(self._stats["finish_reasons"])
            data["turn_ledger"] = list(self._stats["turn_ledger"])
        est = estimate_cost_usd(
            data["prompt_tokens"],
            data["completion_tokens"],
            data["cached_tokens"],
            self.pricing_per_m,
        )
        data["cost_usd"] = data["wire_cost_usd"] if data["wire_cost_usd"] > 0 else est
        return data

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


def start_live_gateway(
    endpoint_id,
    model_id,
    event_bus=None,
    run_id="",
    max_turns=0,
    max_total_tokens=0,
    max_cost_usd=0.0,
    request_timeout_sec=180,
    target=None,
):
    """Start a LoopbackTelemetryGateway from a resolved catalog target dict."""
    if target is None:
        from hotfix_studio import catalog

        target = catalog.resolve_target_spec(endpoint_id=endpoint_id, model_id=model_id)
    is_openrouter = target["endpoint_id"] == "openrouter"
    routing = target.get("openRouterRouting") if (is_openrouter and target.get("openRouterRouting")) else None
    pricing = target.get("cost") if is_openrouter else None
    gw = LoopbackTelemetryGateway(
        upstream_base_url=target["base_url"],
        upstream_api_key=target["api_key"],
        default_model=target["model_id"],
        openrouter_routing=routing,
        pricing_per_m=pricing,
        max_turns=max_turns,
        max_total_tokens=max_total_tokens,
        max_cost_usd=max_cost_usd,
        request_timeout_sec=request_timeout_sec,
        event_bus=event_bus,
        run_id=run_id,
        endpoint_id=target["endpoint_id"],
    )
    gw.start()
    return gw, target