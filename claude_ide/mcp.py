"""The subset of MCP (JSON-RPC 2.0) that Claude Code speaks to an IDE."""

import json

_PROTOCOL_VERSION = "2025-03-26"
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_INTERNAL_ERROR = -32603


def notification(method, params):
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": params})


def respond(message, tools):
    """Return the reply to one incoming message, or None if it needs none.

    ``tools`` maps a name to ``(description, input_schema, function)``; the
    function receives the call arguments and returns a JSON-serializable value.
    """
    if "id" not in message or "method" not in message:
        return None  # a notification, or a response to something we never asked

    method = message["method"]
    params = message.get("params") or {}
    if method == "initialize":
        return _result(
            message,
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "Sublime Text", "version": "1.0.0"},
            },
        )
    if method == "ping":
        return _result(message, {})
    if method == "tools/list":
        listing = [
            {"name": name, "description": description, "inputSchema": schema}
            for name, (description, schema, _) in tools.items()
        ]
        return _result(message, {"tools": listing})
    if method == "tools/call":
        name = params.get("name")
        if name not in tools:
            # Claude Code probes for tools such as openDiff without checking the
            # list; an error makes it carry on without them.
            return _error(message, _INVALID_PARAMS, "unknown tool: {}".format(name))
        try:
            value = tools[name][2](params.get("arguments") or {})
        except Exception as exception:  # report it rather than leave Claude waiting
            return _error(message, _INTERNAL_ERROR, str(exception))
        return _result(message, {"content": [{"type": "text", "text": json.dumps(value)}]})
    return _error(message, _METHOD_NOT_FOUND, "method not found: {}".format(method))


def _result(message, result):
    return json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})


def _error(message, code, text):
    error = {"code": code, "message": text}
    return json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": error})
