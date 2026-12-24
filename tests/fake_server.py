"""A tiny MCP-like stdio server for the proxy tests. ``mode`` in the arguments picks a reply."""

import json
import sys

DATA = {"name": "Ann", "tags": ["a", "b"]}


def text(value):
    return {"type": "text", "text": value if isinstance(value, str) else json.dumps(value)}


def reply(args):
    mode, data = args.get("mode"), {**DATA, "n": args.get("n", 0)}
    if mode == "empty":
        return {"content": [text("{}")]}
    if mode == "error":
        return {"content": [text("")], "isError": True}
    if mode == "image":
        return {"content": [{"type": "image", "data": "AA==", "mimeType": "image/png"}]}
    if mode == "structured":
        return {"content": [text(data)], "structuredContent": data}
    if mode == "structured-bad":
        return {"content": [text("summary only")], "structuredContent": {**data, "name": None}}
    return {"content": [text(data)]}


for line in sys.stdin.buffer:
    message = json.loads(line)
    params = message.get("params", {})
    if message.get("method") == "tools/list":
        tool = {"name": "get", "inputSchema": {}, "outputSchema": {"type": "object"}}
        result = {"tools": [tool]}
    elif message.get("method") == "tools/call":
        if params["arguments"].get("mode") == "exit":
            sys.exit(3)
        result = reply(params["arguments"])
    else:
        result = {"echo": params}
    # Unusual spacing on purpose: the proxy must not reformat what it does not change.
    out = json.dumps({"jsonrpc": "2.0",  "id": message.get("id"), "result": result}, indent=None,
                     separators=(" , ", " : "))  # fmt: skip
    sys.stdout.write(out + "\n")
    sys.stdout.flush()
