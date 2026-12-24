"""A transparent stdio proxy for MCP servers.

It starts the real server as a child process and copies every message in both directions, byte
for byte. Two kinds of message are changed:

* The reply to a ``tools/call`` whose result looks unusual gets one extra text block, the
  warning. Several popular clients show the model only ``structuredContent`` when a result has
  it, which would hide the warning. So a flagged result carries its data as text instead.
* For the same reason ``outputSchema`` is left out of the ``tools/list`` reply: a client that
  knows it would reject a result without ``structuredContent``.

``keep_structured=True`` switches both of these adjustments off. If anything goes wrong inside
ToolNorm, the original message is passed on untouched.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import signal
import subprocess
import sys
import threading
from typing import IO, Any

from .guard import ToolNorm

MAX_MESSAGE = 8 * 1024 * 1024  # larger messages are passed on without a check


def log(message: str) -> None:
    print(f"[toolnorm] {message}", file=sys.stderr, flush=True)


def payload(result: dict[str, Any]) -> Any:
    """The data inside an MCP tool result, or ``...`` if there is nothing ToolNorm can read."""
    structured = result.get("structuredContent")
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]  # how SDKs wrap a plain list or string
        return structured
    blocks = result.get("content") or []
    texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    if len(texts) != len(blocks):
        return ...  # images, audio, resources
    if len(texts) <= 1:
        return texts[0] if texts else ""
    return [_parsed(text) for text in texts]


def _parsed(text: str) -> Any:
    if text.lstrip()[:1] in ("{", "["):
        with contextlib.suppress(ValueError, RecursionError):
            return json.loads(text)
    return text


class Interceptor:
    """Matches replies to their requests and adds warnings."""

    def __init__(
        self,
        guard: ToolNorm,
        *,
        observe_only: bool = False,
        first: bool = False,
        keep_structured: bool = False,
    ):
        self.guard = guard
        self.observe_only = observe_only
        self.first = first
        self.keep_structured = keep_structured or observe_only
        self._calls: dict[Any, tuple[str, Any]] = {}
        self._lists: set[Any] = set()

    def from_client(self, line: bytes) -> None:
        if b"tools" not in line and b"cancelled" not in line:
            return
        for message in _messages(line):
            method, params = message.get("method"), message.get("params") or {}
            if method == "tools/call" and "id" in message:
                call = (str(params.get("name")), params.get("arguments") or {})
                self._calls[message["id"]] = call
            elif method == "tools/list" and "id" in message:
                self._lists.add(message["id"])
            elif method == "notifications/cancelled":
                self._calls.pop(params.get("requestId"), None)

    def from_server(self, line: bytes) -> bytes:
        if not (self._calls or self._lists) or len(line) > MAX_MESSAGE:
            return line
        messages = _messages(line)
        changed = False
        for message in messages:
            if "method" in message or "id" not in message:
                continue
            result = message.get("result")
            if message["id"] in self._lists:
                self._lists.discard(message["id"])
                changed |= self._simplify(result)
            elif call := self._calls.pop(message["id"], None):
                changed |= self._judge(call, result)
        if not changed:
            return line
        body = messages if line.lstrip()[:1] == b"[" else messages[0]
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        return text.encode("utf-8", "surrogatepass") + b"\n"

    def _simplify(self, result: Any) -> bool:
        if self.keep_structured or not isinstance(result, dict):
            return False
        dropped = [t.pop("outputSchema", None) for t in result.get("tools") or []]
        return any(item is not None for item in dropped)

    def _judge(self, call: tuple[str, Any], result: Any) -> bool:
        if not isinstance(result, dict) or result.get("isError"):
            return False
        if result.get("resultType", "complete") != "complete" or "content" not in result:
            return False  # a task handle or a request for more input, not a result yet
        data = payload(result)
        if data is ...:
            return False
        verdict = self.guard.check(*call, data)
        if verdict.ok:
            return False
        log(f"{call[0]}: {'; '.join(f.message for f in verdict.findings)}")
        if self.observe_only:
            return False
        content = list(result["content"])
        if "structuredContent" in result and not self.keep_structured:
            structured = result.pop("structuredContent")
            texts = [_parsed(b["text"]) for b in content if b.get("type") == "text"]
            if structured not in texts and {"result": texts[0] if texts else ...} != structured:
                content.append({"type": "text", "text": json.dumps(structured)})
        block = {"type": "text", "text": verdict.warning}
        result["content"] = [block, *content] if self.first else [*content, block]
        return True


def _messages(line: bytes) -> list[dict[str, Any]]:
    data = json.loads(line)
    items = data if isinstance(data, list) else [data]
    return [item for item in items if isinstance(item, dict)]


def _send(stream: IO[bytes], data: bytes) -> bool:
    try:
        stream.write(data)
        stream.flush()
    except (BrokenPipeError, ValueError, OSError):
        return False
    return True


def run(command: list[str], interceptor: Interceptor | None) -> int:
    """Run ``command`` as the real MCP server until either side closes. Returns its exit code.
    Without an interceptor it only copies."""
    program = shutil.which(command[0])
    if program is None:
        log(f"command not found: {command[0]}")
        return 127
    child = subprocess.Popen([program, *command[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert child.stdin and child.stdout
    child_in, child_out = child.stdin, child.stdout

    def stop(*_: Any) -> None:
        child.terminate()

    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        if hasattr(signal, name):
            with contextlib.suppress(ValueError):  # not on the main thread
                signal.signal(getattr(signal, name), stop)

    def upstream() -> None:
        for line in iter(sys.stdin.buffer.readline, b""):
            try:
                if interceptor:
                    interceptor.from_client(line)
            except Exception as exc:
                log(f"could not read a request ({exc!r}); passed on unchecked")
            if not _send(child_in, line):
                break
        with contextlib.suppress(OSError):
            child_in.close()  # tells the server that the client is gone
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.terminate()

    threading.Thread(target=upstream, daemon=True).start()
    for line in iter(child_out.readline, b""):
        try:
            out = interceptor.from_server(line) if interceptor else line
        except Exception as exc:
            log(f"check failed ({exc!r}); result passed on unchecked")
            out = line
        if not _send(sys.stdout.buffer, out):
            break
    try:
        return child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill()
        return child.wait()
