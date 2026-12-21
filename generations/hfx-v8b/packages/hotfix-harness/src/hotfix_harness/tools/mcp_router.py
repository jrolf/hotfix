"""Stateful ``MCPConnectionManager``, Streamable HTTP client, and Direct-vs-Gateway MCP router.

Hotfix V5 (`hfx-v5a`) upgrades MCP support with:
  1. ``MCPConnectionManager`` holding lazy or background-connected servers with a ``10 s``
     per-server handshake timeout and structured health states:
     ``"connected" | "missing_secret" | "auth_failed" | "unreachable" | "idle"``.
  2. Complete immunity to ``KeyError: 'tools'`` when raw specs or failed/malformed MCP servers
     are passed into ``build_mcp_tools``.
  3. Controlled MCP access across ``researcher``, ``scout``, ``builder`` (when MCP servers are
     connected), and custom specialists declaring ``mcp`` in frontmatter, plus read-only
     ``mcp_status`` and ``mcp_search_tools`` on the interactive Strategist.
  4. Project-local ``.hotfix/mcp.json`` / ``.tfc/mcp.json`` ignored unless ``trusted=True`` and
     stdio subprocesses launched with ``scrubbed_subprocess_env()``.

Hotfix V7a adds what the two manual sessions proved was missing:
  5. ``StreamableHTTPMCPClient``, a stdlib client that is the default transport for ``http(s)``
     servers. It advertises ``Accept: application/json, text/event-stream``, performs the
     initialize handshake, echoes ``Mcp-Session-Id``, parses both reply shapes, and turns a
     ``401``/``403`` into browser-sign-in guidance instead of a raw status code.
  6. ``transport`` and a secret-redacted ``target`` on every status row, so a server that is
     already connected is visible before it is added a second time.
  7. ``mcp_call`` and ``mcp_list`` mountable at interactive Depth 0 through a per-call server
     lookup, so one tool invocation on a connected server needs no specialist spawn.
"""

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from thoughtflow import MCP, TOOL

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.sovereignty.secrets import build_subprocess_env, get_secret, scrubbed_subprocess_env
from hotfix_harness.tools.common import check_abort, finalize_tool_output


# Cursor writes ``${env:VAR}`` while Hotfix's own configs write ``${VAR}`` or ``$VAR``;
# all three spellings name the same secret, so one pattern matches all of them and the
# helpers below read group 1, 2, or 3 in that order.
_ENV_VAR_RE = re.compile(
    r"\$\{env:([A-Za-z0-9_]+)\}|\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)"
)

# Cursor's own path macros use the ``${name}`` spelling, so the generic pattern above
# matches them too. They are paths, not secrets, and are expanded before scanning; this
# set stops a raw entry that still carries one from being reported as a missing secret.
_PATH_MACROS = frozenset({"userHome", "workspaceFolder"})

# Shells whose ``-c <script>`` argument is a program body, not an argument list. A bare
# ``$VAR`` inside that body belongs to the shell that will run it, so it is not a secret
# reference the harness should resolve or report missing.
_INLINE_SH_BINARIES = frozenset({"sh", "bash", "zsh", "dash"})

# Query-string and header parameters whose values are credentials. They are masked in
# ``mcp_status`` targets even when their value was never registered for redaction.
_SECRETISH_KEY_RE = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|SIG|CREDENTIAL)", re.IGNORECASE)


def _placeholder_name(match):
    """Return the secret name captured by any of the three placeholder spellings."""
    return match.group(1) or match.group(2) or match.group(3) or ""


def _inline_script_arg_index(raw_entry):
    """Return the ``args`` index of an inline shell script body, or ``None``.

    ``sh -c "echo $HOME"`` is the one place a bare ``$VAR`` is a shell variable of the
    child process rather than a secret the harness must resolve. Returning the index lets
    both the placeholder scanner and the expander skip exactly that argument.
    """
    if not isinstance(raw_entry, dict):
        return None
    command = os.path.basename(str(raw_entry.get("command") or "").strip()).lower()
    if command not in _INLINE_SH_BINARIES:
        return None
    args = raw_entry.get("args")
    if not isinstance(args, list):
        return None
    for idx, item in enumerate(args):
        if str(item).strip() == "-c" and idx + 1 < len(args):
            return idx + 1
    return None


def extract_secret_placeholders(raw_entry):
    """Return sorted list of ``$VAR`` / ``${VAR}`` / ``${env:VAR}`` names referenced in an MCP entry.

    A bare ``$VAR`` inside the inline shell-script argument of ``sh -c`` / ``bash -c`` is
    skipped: that token belongs to the child shell, so reporting it missing would block a
    perfectly good imported server. Braced forms (``${VAR}`` and Cursor's ``${env:VAR}``)
    are still collected there, because Cursor expands those before the child ever runs.
    """
    found = set()

    def _walk(val, skip_bare=False):
        if isinstance(val, str):
            for m in _ENV_VAR_RE.finditer(val):
                is_bare_shell_var = bool(m.group(3))
                if skip_bare and is_bare_shell_var:
                    continue
                name = _placeholder_name(m)
                if name and name not in _PATH_MACROS:
                    found.add(name)
        elif isinstance(val, dict):
            for v in val.values():
                _walk(v)
        elif isinstance(val, list):
            for item in val:
                _walk(item)

    if not isinstance(raw_entry, dict):
        _walk(raw_entry)
        return sorted(found)

    script_index = _inline_script_arg_index(raw_entry)
    for key, value in raw_entry.items():
        if key == "args" and isinstance(value, list) and script_index is not None:
            for idx, item in enumerate(value):
                _walk(item, skip_bare=(idx == script_index))
        else:
            _walk(value)
    return sorted(found)


def find_missing_secrets(raw_entry, home_dir=None):
    """Return sorted list of placeholder secret names that have no configured value."""
    missing = []
    for var_name in extract_secret_placeholders(raw_entry):
        val = get_secret(var_name, home_dir=home_dir, check_keychain=False)
        if not val:
            missing.append(var_name)
    return missing


def _expand_secret_vars(value, home_dir=None):
    """Expand ``$VAR``, ``${VAR}``, and ``${env:VAR}`` placeholders through ``get_secret``."""
    if not isinstance(value, str):
        return value

    def _repl(match):
        var_name = _placeholder_name(match)
        return get_secret(var_name, home_dir=home_dir, check_keychain=False)

    return _ENV_VAR_RE.sub(_repl, value)


def expand_path_macros(value, user_home=None, workspace_dir=None):
    """Expand Cursor's ``${userHome}`` and ``${workspaceFolder}`` macros in one string.

    Cursor writes these macros into ``command``, ``args``, ``env``, ``url``, and
    ``headers``; left literal, the harness would try to spawn a binary named
    ``${userHome}`` or scan ``${userHome}`` for a missing secret. Expansion happens
    before secret scanning so the scan sees the real path and the real placeholder set.
    """
    if not isinstance(value, str):
        return value
    home = str(user_home or os.path.expanduser("~"))
    workspace = str(workspace_dir or os.getcwd())
    expanded = value.replace("${userHome}", home)
    expanded = expanded.replace("${workspaceFolder}", workspace)
    return expanded


def expand_entry_macros(entry, user_home=None, workspace_dir=None):
    """Return a copy of one MCP entry with path macros expanded in every string field.

    ``args`` and ``env`` values are walked too because a stdio server commonly carries
    the workspace path in an argument and the home path in an environment variable.
    """
    raw = dict(entry or {})
    out = {}
    for key, value in raw.items():
        if isinstance(value, str):
            out[key] = expand_path_macros(value, user_home=user_home, workspace_dir=workspace_dir)
        elif isinstance(value, list):
            out[key] = [
                expand_path_macros(item, user_home=user_home, workspace_dir=workspace_dir)
                for item in value
            ]
        elif isinstance(value, dict):
            out[key] = {
                str(k): expand_path_macros(v, user_home=user_home, workspace_dir=workspace_dir)
                for k, v in value.items()
            }
        else:
            out[key] = value
    return out


def normalize_mcp_spec_entry(name, entry, source="runtime", home_dir=None, user_home=None, workspace_dir=None):
    """Normalize one ``mcpServers[name]`` dict, preserving raw placeholders for secret checks.

    Cursor's ``${userHome}`` and ``${workspaceFolder}`` macros are expanded first, in every
    string field, because the placeholder scanner would otherwise read them as secret names
    (``userHome`` is not a secret), and secret expansion runs last so the stored spec holds
    real values while ``raw_entry`` keeps the placeholders for later secret checks.
    ``user_home`` names the macOS/Linux account home; ``home_dir`` names the Hotfix home
    (``~/.hotfix``). They are different directories and both are needed here.
    """
    raw = dict(entry or {})
    raw = expand_entry_macros(raw, user_home=user_home, workspace_dir=workspace_dir)
    req_secrets = extract_secret_placeholders(raw)
    missing_secrets = find_missing_secrets(raw, home_dir=home_dir)
    return {
        "name": str(name),
        "url": _expand_secret_vars(raw.get("url"), home_dir=home_dir),
        "command": raw.get("command"),
        "args": [str(a) for a in (raw.get("args") or [])],
        "headers": {
            str(k): _expand_secret_vars(v, home_dir=home_dir)
            for k, v in (raw.get("headers") or {}).items()
        },
        "env": {
            str(k): _expand_secret_vars(v, home_dir=home_dir)
            for k, v in (raw.get("env") or {}).items()
        },
        "raw_entry": raw,
        "required_secrets": req_secrets,
        "missing_secrets": missing_secrets,
        "mode": raw.get("mode") or "auto",
        "source": source,
    }


def load_mcp_specs(cwd, trusted=False, home_dir=None):
    """Load enabled MCP server specs strictly from ``<HOTFIX_HOME>/mcp.json`` and (if trusted) ``<cwd>/.hotfix/mcp.json``."""
    paths = [os.path.join(home_dir or hotfix_home(), "mcp.json")]
    if trusted and cwd:
        paths.append(os.path.join(project_hotfix_dir(cwd), "mcp.json"))
        paths.append(os.path.join(project_legacy_tfc_dir(cwd), "mcp.json"))

    by_name = {}
    order = []
    for path in paths:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            continue
        servers = doc.get("mcpServers") if isinstance(doc, dict) else None
        if not isinstance(servers, dict):
            continue

        for name, entry in servers.items():
            if not isinstance(entry, dict) or entry.get("enabled", True) is False:
                continue
            spec = normalize_mcp_spec_entry(name, entry, source=path, home_dir=home_dir)
            if name not in by_name:
                order.append(name)
            by_name[name] = spec

    return [by_name[n] for n in order]


def classify_mcp_error(exc):
    """Classify an MCP connection exception into ``auth_failed`` or ``unreachable``.

    One definition, used by the connection manager and by ``manage_mcp``, so a failed
    handshake and a status row always speak the same vocabulary.
    """
    msg = str(exc or "").lower()
    if any(tok in msg for tok in ("401", "403", "unauthorized", "forbidden", "invalid token", "authentication", "auth")):
        return "auth_failed"
    return "unreachable"


class MCPAuthRequiredError(RuntimeError):
    """Raised when an HTTP MCP endpoint answers 401/403 instead of serving JSON-RPC.

    A distinct type keeps the browser-sign-in case legible to callers without string
    sniffing the whole error body.
    """


# The two media types a Streamable HTTP MCP server may answer with. Both are offered on
# every POST because the spec lets a server choose per request, and servers that only
# answer event streams (GitBook, for one) reject a POST that does not advertise them.
_MCP_ACCEPT = "application/json, text/event-stream"
_MCP_PROTOCOL_VERSION = "2025-03-26"


def _iter_sse_event_data(raw_text):
    """Yield the joined ``data:`` payload of every SSE event block in ``raw_text``.

    Server-Sent Events frames one payload per block, terminated by a blank line. Lines
    beginning with ``:`` are comments (keepalives), and ``event:`` / ``id:`` / ``retry:``
    carry no JSON-RPC payload. Multi-line ``data:`` values belong to one payload joined
    with newlines, as the SSE spec requires.
    """
    data_lines = []
    for line in str(raw_text or "").splitlines():
        if not line.strip():
            if data_lines:
                yield "\n".join(data_lines)
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
    if data_lines:
        yield "\n".join(data_lines)


class StreamableHTTPMCPClient:
    """Stdlib Streamable HTTP MCP client used as the harness default for ``http(s)`` servers.

    ``thoughtflow.MCP``'s HTTP transport posts only ``Content-Type: application/json`` and
    parses the reply as one JSON document. Every current Streamable HTTP MCP server,
    including the GitBook endpoint that failed in the V7a sessions, answers an event
    stream and rejects the request with ``406 Not Acceptable`` when the client does not
    advertise ``text/event-stream``. This class speaks the transport the servers actually
    use, with no third-party dependency:

    - POSTs JSON-RPC 2.0 with ``Accept: application/json, text/event-stream``, keeping any
      user-configured headers and their own accept tokens.
    - Performs ``initialize`` then ``notifications/initialized`` on construction, and
      echoes ``Mcp-Session-Id`` on every later request when the server issued one.
    - Accepts either an event-stream reply (matching the JSON-RPC id across events) or a
      plain JSON reply, and treats ``202`` / empty bodies as acknowledged notifications.
    - Turns ``401`` / ``403`` into an instruction to sign in through ``mcp-remote`` rather
      than a raw status code the model cannot act on.

    Example::

        client = StreamableHTTPMCPClient("https://example.test/mcp", headers={"X-Tenant": "docs"})
        tools = client.list_tools()
        text = client.call_tool(tools[0].name, {"query": "install"})
    """

    def __init__(self, url, headers=None, timeout=60, opener=None):
        """Connect to ``url``, perform the MCP handshake, and cache nothing else.

        ``opener`` is an injectable transport taking ``(request, timeout)`` and returning
        a response object with ``status``, ``headers``, and ``read()``. Tests pass a fake
        here; production always uses :func:`urllib.request.urlopen`.
        """
        self.url = str(url or "")
        self.server = self.url
        self.transport = "http"
        self.tools = []
        self.timeout = timeout
        self._headers = dict(headers or {})
        self._opener = opener or self._urlopen
        self._request_id = 0
        self._session_id = ""
        self._initialize()

    @staticmethod
    def _urlopen(request, timeout):
        """Default transport: one ``urllib`` request with the client timeout."""
        return urllib.request.urlopen(request, timeout=timeout)

    def _next_id(self):
        """Return the next monotonically increasing JSON-RPC id."""
        self._request_id += 1
        return self._request_id

    def _client_info(self):
        """Return the ``clientInfo`` block, naming the running harness generation."""
        version = "0"
        try:
            from hotfix_harness import __version__

            version = str(__version__)
        except Exception:
            pass
        return {"name": "hotfix-harness", "version": version}

    def _build_headers(self):
        """Merge user headers with the two headers this transport requires.

        ``Content-Type`` is always JSON. ``Accept`` keeps every token the user configured
        and appends the two media types the protocol requires, so a user header can
        narrow but never strand the client without ``text/event-stream``.
        """
        merged = {str(k): str(v) for k, v in self._headers.items()}
        accept_tokens = []
        for key in list(merged):
            if key.lower() == "accept":
                for token in merged.pop(key).split(","):
                    clean = token.strip()
                    if clean and clean not in accept_tokens:
                        accept_tokens.append(clean)
        for token in _MCP_ACCEPT.split(","):
            clean = token.strip()
            if clean and clean not in accept_tokens:
                accept_tokens.append(clean)
        merged["Content-Type"] = "application/json"
        merged["Accept"] = ", ".join(accept_tokens)
        if self._session_id:
            merged["Mcp-Session-Id"] = self._session_id
        return merged

    def _post(self, payload):
        """POST one JSON-RPC message and return ``(status, content_type, body_text)``.

        Raises :class:`MCPAuthRequiredError` for ``401``/``403`` and ``RuntimeError`` for
        any other transport failure, with the body attached for diagnosis.
        """
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.url, data=data, headers=self._build_headers(), method="POST")
        try:
            response = self._opener(request, self.timeout)
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            detail = ""
            try:
                detail = redact_text(exc.read().decode("utf-8", errors="replace"))[:600]
            except Exception:
                detail = ""
            if status in (401, 403):
                raise MCPAuthRequiredError(
                    "HTTP %d from %s: this server needs browser sign-in. Complete OAuth through "
                    "`npx mcp-remote %s`, then add the bridge command as a stdio MCP server. %s"
                    % (status, self.url, self.url, detail)
                )
            raise RuntimeError("MCP HTTP error %d from %s: %s" % (status, self.url, detail))
        except urllib.error.URLError as exc:
            raise RuntimeError("MCP HTTP request to %s failed: %s" % (self.url, exc.reason))
        except Exception as exc:
            raise RuntimeError("MCP HTTP request to %s failed: %s" % (self.url, exc))

        try:
            status = int(getattr(response, "status", None) or getattr(response, "code", 0) or 0)
            response_headers = getattr(response, "headers", None)
            session_id = ""
            if response_headers is not None:
                session_id = response_headers.get("Mcp-Session-Id") or response_headers.get("mcp-session-id") or ""
            if session_id:
                self._session_id = str(session_id)
            content_type = ""
            if response_headers is not None:
                content_type = str(response_headers.get("Content-Type") or "")
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

        if isinstance(raw, bytes):
            body_text = raw.decode("utf-8", errors="replace")
        else:
            body_text = str(raw or "")
        return status, content_type, body_text

    @staticmethod
    def _jsonrpc_result(document, request_id):
        """Return the ``result`` of ``document`` when it answers ``request_id``; else ``None``.

        A JSON-RPC error for the matching id raises, because the caller must see it. Any
        other id (a server notification, a reply to an earlier request) is not ours.
        """
        if not isinstance(document, dict):
            return None
        if "id" not in document:
            return None
        if document.get("id") != request_id:
            return None
        if "error" in document:
            err = document.get("error") or {}
            raise RuntimeError(
                "MCP error: %s (%s)" % (err.get("message", "Unknown"), err.get("code", "?"))
            )
        return document.get("result", {})

    def _select_reply(self, status, content_type, body_text, request_id):
        """Extract the JSON-RPC reply for ``request_id`` from either reply shape.

        Event streams are scanned event by event in arrival order, so a matching reply
        behind a notification (the second event, say) is found instead of being mistaken
        for a parse failure. ``202`` and empty bodies are acknowledged notifications and
        return ``None``.
        """
        if status == 202 or not str(body_text or "").strip():
            return None

        lowered = str(content_type or "").lower()
        looks_like_sse = "text/event-stream" in lowered or str(body_text).lstrip().startswith(("event:", "data:", "id:", ":"))
        if looks_like_sse:
            for event_data in _iter_sse_event_data(body_text):
                try:
                    document = json.loads(event_data)
                except ValueError:
                    continue
                result = self._jsonrpc_result(document, request_id)
                if result is not None:
                    return result
            return None

        try:
            document = json.loads(body_text)
        except ValueError:
            preview = redact_text(str(body_text)[:200])
            raise RuntimeError("MCP server %s returned a non-JSON body: %s" % (self.url, preview))
        if isinstance(document, list):
            for item in document:
                result = self._jsonrpc_result(item, request_id)
                if result is not None:
                    return result
            return None
        return self._jsonrpc_result(document, request_id)

    def _rpc(self, method, params=None):
        """Send one JSON-RPC request and return its ``result``.

        Raises ``RuntimeError`` when the server acknowledges without a matching reply,
        because a request that never answers is a broken server, not a success.
        """
        request_id = self._next_id()
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        status, content_type, body_text = self._post(payload)
        result = self._select_reply(status, content_type, body_text, request_id)
        if result is None:
            raise RuntimeError(
                "MCP server %s answered HTTP %s without a JSON-RPC reply to %s (content-type %r)."
                % (self.url, status, method, content_type)
            )
        return result

    def _notify(self, method, params=None):
        """Send one JSON-RPC notification; a 202 or empty body is the expected answer."""
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._post(payload)

    def _initialize(self):
        """Perform the MCP handshake: ``initialize`` then ``notifications/initialized``.

        Every Streamable HTTP server expects this sequence before ``tools/list``; the
        ``Mcp-Session-Id`` a server issues here (if any) is echoed on all later requests.
        """
        self._rpc("initialize", {
            "protocolVersion": _MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": self._client_info(),
        })
        self._notify("notifications/initialized", {})

    def list_tools(self):
        """Discover the server's tools as ``thoughtflow.TOOL`` objects and cache them.

        The returned objects call back into this client by the server's unprefixed tool
        name, matching ``thoughtflow.MCP`` so the router treats both clients identically.
        """
        result = self._rpc("tools/list", {})
        raw_tools = result.get("tools") if isinstance(result, dict) else []
        self.tools = []
        for raw in raw_tools or []:
            raw_name = str((raw or {}).get("name") or "")
            if not raw_name:
                continue
            tool = TOOL(
                name=raw_name,
                description=str(raw.get("description") or ""),
                parameters=raw.get("inputSchema") or {"type": "object", "properties": {}},
                fn=self._make_tool_caller(raw_name),
            )
            self.tools.append(tool)
        return list(self.tools)

    def _make_tool_caller(self, tool_name):
        """Return a ``fn(**kwargs)`` closure that invokes ``tool_name`` on this server."""

        def call_tool(**kwargs):
            """Call the bound MCP tool with keyword arguments."""
            return self.call_tool(tool_name, kwargs)

        call_tool.__name__ = tool_name
        return call_tool

    def call_tool(self, name, arguments=None):
        """Invoke ``name`` on the server, returning its text (or content list) result."""
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        content = result.get("content", []) if isinstance(result, dict) else []
        if isinstance(result, dict) and result.get("isError"):
            if len(content) == 1 and content[0].get("type") == "text":
                detail = content[0].get("text", "Unknown error")
            else:
                detail = str(content)
            raise RuntimeError("MCP tool '%s' error: %s" % (name, detail))
        if len(content) == 1 and content[0].get("type") == "text":
            return content[0].get("text", "")
        return content

    def close(self):
        """Close the client. HTTP is stateless, so this only drops the cached tools."""
        self.tools = []

    def __str__(self):
        """Return a concise string representation."""
        return "StreamableHTTPMCPClient(%s, tools=%d)" % (self.url[:60], len(self.tools))

    def __repr__(self):
        """Return a detailed string representation."""
        return "StreamableHTTPMCPClient(url=%r, tools=%d)" % (self.url, len(self.tools))


def _redact_url_target(url):
    """Return ``url`` with credential-shaped query values masked.

    ``redact_text`` only removes values that are already registered secrets; an imported
    config can carry a token that was never registered, so the query string is masked by
    parameter name as well. The path and host stay readable, which is the whole point of
    showing a target in ``mcp_status``.
    """
    raw = str(url or "")
    parsed = urllib.parse.urlsplit(raw)
    # Basic-auth userinfo is a credential wherever it sits in the URL, so it never
    # reaches a status row even when it was never registered for redaction.
    netloc = parsed.netloc
    if "@" in netloc:
        userinfo, _, host_part = netloc.rpartition("@")
        netloc = "[redacted]@%s" % host_part
    if not parsed.query:
        without_userinfo = urllib.parse.urlunsplit((
            parsed.scheme,
            netloc,
            parsed.path,
            "",
            parsed.fragment,
        ))
        return redact_text(without_userinfo)
    masked_pairs = []
    for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        if _SECRETISH_KEY_RE.search(str(key)):
            masked_pairs.append("%s=[redacted:%s]" % (key, key))
        else:
            masked_pairs.append("%s=%s" % (key, value))
    masked_url = urllib.parse.urlunsplit((
        parsed.scheme,
        netloc,
        parsed.path,
        "&".join(masked_pairs),
        parsed.fragment,
    ))
    return redact_text(masked_url)


def _summarize_args(args, max_items=4):
    """Return a short, credential-masked rendering of a stdio server's argument list.

    A value that follows a flag named like a credential (``--api-key``) is masked, as is
    the value half of ``--token=...``. Everything else is truncated so one long argument
    cannot dominate the status line.
    """
    rendered = []
    raw_args = [str(a) for a in (args or [])]
    mask_next = False
    for item in raw_args[:max_items]:
        if mask_next:
            rendered.append("[redacted]")
            mask_next = False
            continue
        if "=" in item:
            key, _, _value = item.partition("=")
            if _SECRETISH_KEY_RE.search(key):
                rendered.append("%s=[redacted]" % key)
                continue
        if item.startswith("-") and _SECRETISH_KEY_RE.search(item):
            rendered.append(item)
            mask_next = True
            continue
        rendered.append(item[:60])
    if len(raw_args) > max_items:
        rendered.append("... (+%d more)" % (len(raw_args) - max_items))
    return redact_text(" ".join(rendered))


def canonical_url(url):
    """Return a comparison form of ``url``: lowercased scheme and host, no trailing slash.

    ``https://Docs.Example/mcp/`` and ``https://docs.example/mcp`` are the same endpoint,
    and a duplicate check that misses that adds a second dead copy, which is exactly the
    failure this slice repairs.
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if not parsed.scheme:
        return raw.rstrip("/").lower()
    path = parsed.path.rstrip("/")
    return urllib.parse.urlunsplit((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        path,
        parsed.query,
        "",
    ))


def canonical_argv(command, args):
    """Return a comparison form of a stdio server's ``command`` plus its argument list."""
    cmd = str(command or "").strip()
    if not cmd:
        return ""
    joined = [cmd] + [str(a) for a in (args or [])]
    return " ".join(joined).strip()


def entries_share_target(existing_entry, new_entry):
    """Return True when two MCP entries point at the same endpoint or the same command.

    This is the one definition of "the same server" for both the live manager and the
    config file on disk, so a duplicate is detected identically whether the first copy
    is connected in memory or merely written to ``mcp.json``. A URL comparison ignores
    case, a trailing slash, and the query string (an auth token differs per session but
    the server does not); a stdio comparison requires the same command and every argument,
    because a different argument list is a different server.
    """
    existing_url = canonical_url((existing_entry or {}).get("url"))
    new_url = canonical_url((new_entry or {}).get("url"))
    if existing_url and new_url:
        return existing_url.split("?")[0] == new_url.split("?")[0]

    existing_argv = canonical_argv((existing_entry or {}).get("command"), (existing_entry or {}).get("args"))
    new_argv = canonical_argv((new_entry or {}).get("command"), (new_entry or {}).get("args"))
    if existing_argv and new_argv:
        return existing_argv == new_argv
    return False


def describe_mcp_target(spec):
    """Return ``(transport, target)`` describing one normalized MCP spec.

    ``transport`` is ``"http"`` for URL servers and ``"stdio"`` for command servers.
    ``target`` is the URL, or the command plus a bounded argument summary, with every
    credential-shaped token masked. This is what makes a duplicate server visible in
    ``mcp_status`` before the agent adds it a second time.
    """
    entry = spec or {}
    url = str(entry.get("url") or "").strip()
    if url:
        return "http", _redact_url_target(url)
    command = str(entry.get("command") or "").strip()
    args_summary = _summarize_args(entry.get("args"))
    target = command if not args_summary else "%s %s" % (command, args_summary)
    return "stdio", redact_text(target)


def _normalize_tool_items(listed):
    """Defensively normalize ``client.list_tools()`` output without ever raising ``KeyError``."""
    if isinstance(listed, dict):
        if "error" in listed and "tools" not in listed:
            raise ValueError("MCP list_tools error: %s" % listed.get("error"))
        items = listed.get("tools") or []
    elif isinstance(listed, (list, tuple)):
        items = listed
    else:
        items = []

    normalized = []
    for item in items:
        if item is None:
            continue
        t_name = getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else None)
        if not t_name:
            continue
        t_desc = getattr(item, "description", "") or (item.get("description") if isinstance(item, dict) else "") or ""
        t_params = (
            getattr(item, "parameters", None)
            or (item.get("parameters") if isinstance(item, dict) else None)
            or (item.get("inputSchema") if isinstance(item, dict) else None)
            or {"type": "object", "properties": {}}
        )
        normalized.append({
            "name": str(t_name),
            "description": str(t_desc),
            "parameters": t_params,
        })
    return normalized


def connect_mcp_server(spec, timeout=10, client_factory=None, config=None):
    """Connect to one ``spec`` and return the connected record with its normalized tools.

    The transport picks the default client: a ``url`` spec uses
    :class:`StreamableHTTPMCPClient` because every Streamable HTTP MCP server answers an
    event stream and rejects a request that does not accept one, while a ``command`` spec
    keeps ``thoughtflow.MCP`` over a scrubbed stdio subprocess. ``client_factory`` still
    wins when a caller supplies one, which is how tests inject a fake transport.
    """
    holder = {"client": None, "tools": [], "error": None}
    explicit_factory = client_factory is not None
    mcp_cls = client_factory or MCP

    def _worker():
        try:
            if spec.get("url"):
                factory = mcp_cls if explicit_factory else StreamableHTTPMCPClient
                client = factory(spec["url"], headers=spec.get("headers") or {}, timeout=timeout)
            else:
                if not spec.get("command"):
                    raise ValueError("MCP spec requires 'url' or 'command'.")
                argv = [str(spec["command"])] + list(spec.get("args") or [])
                child_env = build_subprocess_env(config=config)
                child_env.update(spec.get("env") or {})
                client = mcp_cls(argv, env=child_env, timeout=timeout)

            listed = client.list_tools()
            holder["client"] = client
            holder["tools"] = _normalize_tool_items(listed)
        except Exception as exc:
            holder["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ValueError("MCP server %s timed out after %ss" % (spec.get("name") or "unknown", timeout))
    if holder["error"] is not None:
        raise ValueError("MCP server %s failed: %s" % (spec.get("name") or "unknown", holder["error"]))
    return {
        "name": spec["name"],
        "status": "connected",
        "client": holder["client"],
        "tools": holder["tools"],
        "lock": threading.Lock(),
        "mode": spec.get("mode") or "auto",
        "source": spec.get("source") or "runtime",
    }


class MCPConnectionManager:
    """Session-scoped stateful MCP connection manager with structured health states."""

    def __init__(self, specs=None, home_dir=None, timeout=10, client_factory=None):
        self.home_dir = home_dir
        self.timeout = int(timeout or 10)
        self.client_factory = client_factory
        self._lock = threading.Lock()
        self._specs = {}
        self._records = {}
        for item in specs or []:
            if isinstance(item, dict) and item.get("name"):
                self.register_entry(item)

    def register_entry(self, entry):
        """Register either an already-connected server dict or a raw MCP spec dict."""
        name = str(entry.get("name") or "").strip()
        if not name:
            return
        with self._lock:
            if entry.get("client") is not None and isinstance(entry.get("tools"), list):
                rec = dict(entry)
                rec.setdefault("status", "connected")
                rec.setdefault("lock", threading.Lock())
                rec.setdefault("tools", [])
                rec.setdefault("error", "")
                rec.setdefault("missing_secrets", [])
                # A connected record built by ``connect_mcp_server`` carries no url or
                # command, so the normalized spec is passed alongside it and kept for
                # status reporting. Without it, ``mcp_status`` could not show the target
                # of a server added in this same session.
                spec_for_rec = entry.get("spec")
                if isinstance(spec_for_rec, dict) and spec_for_rec:
                    self._specs[name] = spec_for_rec
                else:
                    self._specs[name] = entry
                self._records[name] = rec
                return

            if "raw_entry" in entry:
                spec = normalize_mcp_spec_entry(
                    name,
                    entry["raw_entry"],
                    source=entry.get("source") or "runtime",
                    home_dir=self.home_dir,
                )
            else:
                spec = normalize_mcp_spec_entry(
                    name,
                    entry,
                    source=entry.get("source") or "runtime",
                    home_dir=self.home_dir,
                )
            self._specs[name] = spec
            if spec["missing_secrets"]:
                self._records[name] = {
                    "name": name,
                    "status": "missing_secret",
                    "tools": [],
                    "client": None,
                    "lock": threading.Lock(),
                    "mode": spec.get("mode") or "auto",
                    "missing_secrets": list(spec["missing_secrets"]),
                    "error": "Missing required secret(s): %s" % ", ".join(spec["missing_secrets"]),
                    "source": spec.get("source") or "runtime",
                }
            elif name not in self._records:
                self._records[name] = {
                    "name": name,
                    "status": "idle",
                    "tools": [],
                    "client": None,
                    "lock": threading.Lock(),
                    "mode": spec.get("mode") or "auto",
                    "missing_secrets": [],
                    "error": "",
                    "source": spec.get("source") or "runtime",
                }

    def connect_one(self, name, timeout=None):
        """Connect or re-connect a single registered server and return its status row."""
        srv_name = str(name or "").strip()
        with self._lock:
            raw_spec = self._specs.get(srv_name)
        if raw_spec is None:
            return {"name": srv_name, "status": "unreachable", "tools_count": 0, "error": "Unknown MCP server %r." % srv_name}

        # Re-evaluate secrets right before connecting (in case a secret was just saved!).
        if raw_spec.get("client") is not None and "raw_entry" not in raw_spec and not raw_spec.get("url") and not raw_spec.get("command"):
            with self._lock:
                rec = self._records.get(srv_name) or {}
            return self._format_status_row(rec)

        spec = normalize_mcp_spec_entry(
            srv_name,
            raw_spec.get("raw_entry") or raw_spec,
            source=raw_spec.get("source") or "runtime",
            home_dir=self.home_dir,
        )
        with self._lock:
            self._specs[srv_name] = spec

        if spec["missing_secrets"]:
            rec = {
                "name": srv_name,
                "status": "missing_secret",
                "tools": [],
                "client": None,
                "lock": threading.Lock(),
                "mode": spec.get("mode") or "auto",
                "missing_secrets": list(spec["missing_secrets"]),
                "error": "Missing required secret(s): %s" % ", ".join(spec["missing_secrets"]),
                "source": spec.get("source") or "runtime",
            }
            with self._lock:
                self._records[srv_name] = rec
            return self._format_status_row(rec)

        try:
            connected = connect_mcp_server(
                spec,
                timeout=int(timeout or self.timeout or 10),
                client_factory=self.client_factory,
                config=getattr(self, "config", None),
            )
            connected["missing_secrets"] = []
            connected["error"] = ""
            with self._lock:
                self._records[srv_name] = connected
            return self._format_status_row(connected)
        except Exception as exc:
            status = classify_mcp_error(exc)
            rec = {
                "name": srv_name,
                "status": status,
                "tools": [],
                "client": None,
                "lock": threading.Lock(),
                "mode": spec.get("mode") or "auto",
                "missing_secrets": [],
                "error": str(exc),
                "source": spec.get("source") or "runtime",
            }
            with self._lock:
                self._records[srv_name] = rec
            return self._format_status_row(rec)

    def connect_all(self, background=False, timeout=None):
        """Connect all idle servers (either synchronously or in daemon threads)."""
        with self._lock:
            names = [
                n for n, rec in self._records.items()
                if rec.get("status") in ("idle", "missing_secret")
            ]
        if not names:
            return self.status_rows()

        def _connect_batch():
            threads = []
            for n in names:
                t = threading.Thread(target=self.connect_one, args=(n, timeout), daemon=True)
                t.start()
                threads.append(t)
            for t in threads:
                t.join(int(timeout or self.timeout or 10) + 2)

        if background:
            threading.Thread(target=_connect_batch, daemon=True).start()
            return self.status_rows()

        _connect_batch()
        return self.status_rows()

    def ensure_connected(self):
        """Lazily connect any ``idle`` servers and return all ``connected`` server dicts."""
        with self._lock:
            has_idle = any(rec.get("status") == "idle" for rec in self._records.values())
        if has_idle:
            self.connect_all(background=False)
        return self.connected_servers()

    def connected_servers(self):
        """Return list of currently connected server dicts ready for ``build_mcp_tools``."""
        with self._lock:
            return [
                rec for rec in self._records.values()
                if rec.get("status") == "connected" and rec.get("client") is not None
            ]

    def remove_server(self, name):
        """Disconnect and remove ``name`` from manager state."""
        srv_name = str(name or "").strip()
        with self._lock:
            rec = self._records.pop(srv_name, None)
            self._specs.pop(srv_name, None)
        if rec and rec.get("client") is not None and hasattr(rec["client"], "close"):
            try:
                rec["client"].close()
            except Exception:
                pass
        return rec is not None

    def close_all(self):
        """Close all connected MCP clients cleanly."""
        with self._lock:
            recs = list(self._records.values())
        for rec in recs:
            client = rec.get("client")
            if client is not None and hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass

    def _format_status_row(self, rec):
        """Return one secret-safe health row, including the server's transport and target.

        The target is what makes a duplicate visible: without it, the agent cannot see that
        the URL it is about to add belongs to a server that is already connected under a
        different name.
        """
        tools = rec.get("tools") or []
        srv_name = rec.get("name") or ""
        with self._lock:
            spec = self._specs.get(srv_name) or {}
        # A server registered as already-connected keeps url/command on its record rather
        # than in a normalized spec, so fall back to the record when the spec is bare.
        if not spec.get("url") and not spec.get("command"):
            spec = rec
        transport, target = describe_mcp_target(spec)
        return {
            "name": srv_name,
            "status": rec.get("status") or "unreachable",
            "transport": transport,
            "target": target,
            "tools_count": len(tools),
            "tool_names": [t["name"] for t in tools[:25] if isinstance(t, dict) and t.get("name")],
            "missing_secrets": list(rec.get("missing_secrets") or []),
            "error": str(rec.get("error") or ""),
            "source": str(rec.get("source") or ""),
        }

    def live_lookup(self):
        """Return the current ``{name: connected server dict}`` mapping, connecting idle servers.

        Called by Depth-0 ``mcp_call``/``mcp_list`` on every invocation so a server that
        ``manage_mcp`` added or reconnected mid-session is visible immediately, without
        rebuilding the tool list.
        """
        return {srv["name"]: srv for srv in self.ensure_connected()}

    def find_duplicate_target(self, url=None, command=None, args=None):
        """Return the name of an existing server that targets the same endpoint, or ``""``.

        A URL match ignores case, a trailing slash, the query string, and the transport; a
        stdio match compares the command plus its full argument list. Both are what a
        person means by "that server is already there", and both are what the failed
        session added a second copy of.
        """
        wanted = {"url": url or "", "command": command or "", "args": list(args or [])}
        with self._lock:
            names = list(self._specs.keys())
            specs = dict(self._specs)
        for name in sorted(names):
            if entries_share_target(specs.get(name) or {}, wanted):
                return name
        return ""

    def status_rows(self):
        """Return secret-safe health summaries for every registered server."""
        with self._lock:
            names = sorted(self._records.keys())
            recs = [self._records[n] for n in names]
        return [self._format_status_row(r) for r in recs]

    def status_row(self, name):
        """Return one server's secret-safe health row, or a minimal row when unregistered.

        Public so ``manage_mcp`` can report the status of a connection it just verified
        without reaching into the manager's private formatting.
        """
        srv_name = str(name or "").strip()
        with self._lock:
            rec = self._records.get(srv_name)
        if not rec:
            return {"name": srv_name, "status": "idle", "tools_count": 0}
        return self._format_status_row(rec)

    def search_tools(self, query="", server=None, limit=20):
        """Search tools across connected MCP servers by keyword."""
        self.ensure_connected()
        q = str(query or "").strip().lower()
        srv_filter = str(server or "").strip()
        matches = []
        for srv in self.connected_servers():
            if srv_filter and srv["name"] != srv_filter:
                continue
            for t in srv.get("tools") or []:
                t_name = str(t.get("name") or "")
                t_desc = str(t.get("description") or "")
                if not q or q in t_name.lower() or q in t_desc.lower() or q in srv["name"].lower():
                    matches.append({
                        "server": srv["name"],
                        "tool": t_name,
                        "qualified_name": _safe_tool_name(srv["name"], t_name),
                        "description": t_desc[:240],
                        "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    })
        return matches[: max(1, int(limit or 20))]


def _safe_tool_name(server_name, tool_name):
    """Format ``<server>__<tool>`` sanitized to OpenAI's 64-character identifier limit."""
    clean_srv = re.sub(r"[^A-Za-z0-9_-]", "_", str(server_name))
    clean_tl = re.sub(r"[^A-Za-z0-9_-]", "_", str(tool_name))
    combined = "%s__%s" % (clean_srv, clean_tl)
    return combined[:64]


def _coerce_connected_servers(servers, runtime_ctx=None):
    """Ensure ``build_mcp_tools`` never crashes with ``KeyError: 'tools'`` on raw specs or partial dicts."""
    mgr = (runtime_ctx or {}).get("mcp_manager")
    if mgr is not None and not servers:
        return mgr.ensure_connected()

    ready = []
    for item in servers or []:
        if not isinstance(item, dict):
            continue
        if item.get("client") is not None:
            safe = dict(item)
            safe["tools"] = [
                t for t in (item.get("tools") or [])
                if isinstance(t, dict) and t.get("name")
            ]
            safe.setdefault("lock", threading.Lock())
            ready.append(safe)
        elif mgr is not None and item.get("name"):
            mgr.register_entry(item)
    if mgr is not None and not ready:
        return mgr.ensure_connected()
    return ready


def build_mcp_tools(connected_servers, runtime_ctx, budget_tokens=4000):
    """Route ``connected_servers`` into direct ``TOOL``s or shared ``mcp_list`` + ``mcp_call`` gateway."""
    cal = default_calibrator()
    valid_servers = _coerce_connected_servers(connected_servers, runtime_ctx=runtime_ctx)
    direct_tools = []
    gateway_servers = {}
    used_tokens = 0

    for srv in valid_servers:
        srv_tools = srv.get("tools") or []
        srv_schemas = [
            {
                "type": "function",
                "function": {
                    "name": _safe_tool_name(srv["name"], t["name"]),
                    "description": t.get("description") or "",
                    "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for t in srv_tools
        ]
        est = cal.estimate_tools(srv_schemas)
        mode = srv.get("mode") or "auto"
        use_direct = mode == "direct" or (mode == "auto" and (used_tokens + est) <= int(budget_tokens))

        if use_direct and not runtime_ctx.get("mcp_gateway_only", False):
            used_tokens += est
            for t_spec in srv_tools:
                full_name = _safe_tool_name(srv["name"], t_spec["name"])
                direct_tools.append(_make_direct_mcp_tool(srv, t_spec, full_name, runtime_ctx))
        else:
            gateway_servers[srv["name"]] = srv

    all_lookup = {srv["name"]: srv for srv in valid_servers}
    out = list(direct_tools)
    if gateway_servers or runtime_ctx.get("always_expose_mcp_gateway", False):
        out.append(make_mcp_list_tool(all_lookup, runtime_ctx))
        out.append(make_mcp_call_tool(all_lookup, runtime_ctx))
    return out


def _call_server_tool(srv, tool_name, arguments, runtime_ctx):
    """Thread-safe invocation of one MCP tool with quarantined output shaping."""
    check_abort(runtime_ctx)
    lock = srv.get("lock") or threading.Lock()
    with lock:
        try:
            raw = srv["client"].call_tool(tool_name, arguments or {})
        except Exception as exc:
            return finalize_tool_output("mcp_call", "Error calling %s.%s: %s" % (srv["name"], tool_name, exc), runtime_ctx, is_error=True)
    text = raw if isinstance(raw, str) else json.dumps(raw, indent=2, default=str)
    wrapped = "<untrusted_mcp_data server=\"%s\" tool=\"%s\">\n%s\n</untrusted_mcp_data>" % (
        srv["name"],
        tool_name,
        text,
    )
    return finalize_tool_output("mcp_call", wrapped, runtime_ctx)


def _make_direct_mcp_tool(srv, t_spec, full_name, runtime_ctx):
    """Wrap one MCP tool directly as ``<server>__<tool>``."""
    orig_name = t_spec["name"]

    def _invoke(**kwargs):
        return _call_server_tool(srv, orig_name, kwargs, runtime_ctx)

    return TOOL(
        name=full_name,
        description="[MCP %s] %s" % (srv["name"], t_spec.get("description") or orig_name),
        parameters=t_spec.get("parameters") or {"type": "object", "properties": {}},
        fn=_invoke,
    )


def _resolve_server_lookup(server_lookup):
    """Return the current ``{name: connected server dict}`` mapping for one tool call.

    The interactive Strategist passes a callable rather than a dict, because MCP servers
    connect lazily and ``manage_mcp`` can add one mid-session; resolving at call time is
    what makes a server connected a moment ago visible to the next ``mcp_call`` without
    rebuilding the tool list. A plain dict is returned as-is so existing callers and
    tests keep working unchanged.
    """
    if callable(server_lookup):
        resolved = server_lookup()
        return resolved if isinstance(resolved, dict) else {}
    return server_lookup or {}


def make_mcp_list_tool(server_lookup, runtime_ctx):
    """Build ``mcp_list`` inspecting available MCP servers and tool schemas on demand.

    ``server_lookup`` may be a dict or a zero-argument callable returning the current
    dict; see :func:`_resolve_server_lookup`.
    """

    def _run_mcp_list(server=None):
        check_abort(runtime_ctx)
        lookup = _resolve_server_lookup(server_lookup)
        if not lookup:
            return "(no MCP servers connected)"
        if server:
            srv = lookup.get(str(server))
            if not srv:
                return "Error: unknown MCP server %r. Available: %s" % (server, ", ".join(sorted(lookup)))
            return finalize_tool_output("mcp_list", json.dumps(srv.get("tools") or [], indent=2, sort_keys=True), runtime_ctx)

        lines = []
        for name in sorted(lookup):
            srv = lookup[name]
            srv_tools = srv.get("tools") or []
            tool_names = ", ".join(t["name"] for t in srv_tools[:15])
            lines.append("%s (%d tools): %s" % (name, len(srv_tools), tool_names))
        return finalize_tool_output("mcp_list", "\n".join(lines), runtime_ctx)

    tool = TOOL(
        name="mcp_list",
        description="List connected MCP servers or inspect full tool schemas for a named server.",
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Optional server name to inspect full schemas."},
            },
        },
        fn=_run_mcp_list,
    )
    tool.concurrent_safe = True
    return tool


def make_mcp_call_tool(server_lookup, runtime_ctx):
    """Build ``mcp_call`` invoking any tool on a connected MCP server.

    ``server_lookup`` may be a dict or a zero-argument callable returning the current
    dict; see :func:`_resolve_server_lookup`. The empty case names the reason and the
    next action instead of failing silently, so a single direct call is enough to tell
    "nothing connected", "wrong name", and "wrong tool" apart without ``mcp_list``.
    """

    def _run_mcp_call(server, tool, arguments=None):
        lookup = _resolve_server_lookup(server_lookup)
        srv = lookup.get(str(server or ""))
        if not srv:
            if not lookup:
                return (
                    "Error: no MCP servers are configured. Connect one with mcp_status "
                    "(which reports each server's transport and target) or manage_mcp "
                    "(action='add' or 'discover_external')."
                )
            return "Error: unknown MCP server %r. Connected: %s" % (server, ", ".join(sorted(lookup)))
        return _call_server_tool(srv, str(tool), arguments or {}, runtime_ctx)

    return TOOL(
        name="mcp_call",
        description="Call a tool on a connected MCP server by server name, tool name, and arguments object.",
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Connected MCP server name."},
                "tool": {"type": "string", "description": "Tool name on that server."},
                "arguments": {"type": "object", "description": "JSON object of tool arguments."},
            },
            "required": ["server", "tool"],
        },
        fn=_run_mcp_call,
    )


def make_mcp_status_tool(mcp_manager):
    """Read-only ``mcp_status`` tool (`concurrent_safe = True`) for Depth 0 Strategist."""

    def _run_mcp_status(connect_idle=True):
        if mcp_manager is None:
            return json.dumps({"servers": []}, indent=2)
        if connect_idle:
            mcp_manager.ensure_connected()
        return json.dumps({"servers": mcp_manager.status_rows()}, indent=2, sort_keys=True)

    tool = TOOL(
        name="mcp_status",
        description=(
            "Inspect connection health ('connected', 'missing_secret', 'auth_failed', 'unreachable'), "
            "each server's transport ('http' or 'stdio'), its secret-redacted target (URL or command), "
            "and tool counts for configured MCP servers."
        ),
        parameters={
            "type": "object",
            "properties": {
                "connect_idle": {"type": "boolean", "description": "Attempt lazy handshake for idle servers (default true)."},
            },
        },
        fn=_run_mcp_status,
    )
    tool.concurrent_safe = True
    return tool


def make_mcp_search_tools_tool(mcp_manager):
    """Read-only ``mcp_search_tools`` tool (`concurrent_safe = True`) for Depth 0 Strategist."""

    def _run_mcp_search(query="", server=None, limit=20):
        if mcp_manager is None:
            return json.dumps({"matches": []}, indent=2)
        matches = mcp_manager.search_tools(query=query, server=server, limit=limit)
        return json.dumps({"matches": matches, "count": len(matches)}, indent=2, sort_keys=True)

    tool = TOOL(
        name="mcp_search_tools",
        description="Search tools and parameter schemas across connected MCP servers before delegating to researcher, scout, or builder.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword filter over tool name or description."},
                "server": {"type": "string", "description": "Optional server name filter."},
                "limit": {"type": "integer", "description": "Max matches to return (default 20)."},
            },
        },
        fn=_run_mcp_search,
    )
    tool.concurrent_safe = True
    return tool
