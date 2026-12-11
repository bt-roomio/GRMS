"""The fleet terminal socket: a plain AsyncWebsocketConsumer, so its messages are described by hand."""

from shuttle.v2_consumers import fleet_terminal as terminal

CHANNEL = "fleet_terminal"
TAG = {"name": "fleet_terminal"}

CLOSE_CODES = {
    terminal.CLOSE_FORBIDDEN: "not authenticated",
    terminal.CLOSE_NOT_FOUND: "node not found or not in the user's tenants",
    terminal.CLOSE_UNREACHABLE: "node unreachable, or the shell went away",
    terminal.CLOSE_HOST_KEY: "SSH host key mismatch",
    terminal.CLOSE_SERVER_ERROR: "could not open a shell",
}

BYTES = {"type": "string", "format": "binary"}

MESSAGES = {
    "terminal.input": {
        "name": "terminal.input",
        "title": "Keystrokes",
        "summary": "Binary frame: raw bytes written to the PTY.",
        "contentType": "application/octet-stream",
        "payload": BYTES,
    },
    "terminal.resize": {
        "name": "terminal.resize",
        "title": "Resize",
        "summary": "Text frame. Any other text frame is dropped.",
        "payload": {
            "type": "object",
            "required": ["type"],
            "properties": {
                "type": {"const": "resize"},
                "cols": {"type": "integer", "minimum": 1, "maximum": terminal.MAX_COLS, "default": 80},
                "rows": {"type": "integer", "minimum": 1, "maximum": terminal.MAX_ROWS, "default": 24},
            },
        },
    },
    "terminal.output": {
        "name": "terminal.output",
        "title": "Output",
        "summary": "Binary frame: raw bytes from the PTY (stdout and stderr).",
        "contentType": "application/octet-stream",
        "payload": BYTES,
    },
    "terminal.exit": {
        "name": "terminal.exit",
        "title": "Shell exited",
        "summary": "Text frame sent before the server closes the socket.",
        "payload": {
            "type": "object",
            "properties": {"type": {"const": "exit"}, "status": {"type": ["integer", "null"]}},
        },
    },
    "terminal.error": {
        "name": "terminal.error",
        "title": "Error",
        "summary": "Text frame sent right before closing with one of the 4xxx codes.",
        "payload": {
            "type": "object",
            "properties": {"type": {"const": "error"}, "message": {"type": "string"}},
        },
    },
}


def channel() -> dict:
    codes = "\n".join(f"- `{code}`: {meaning}" for code, meaning in CLOSE_CODES.items())
    return {
        "address": "/api/ws/v2/fleet/terminal/{node_id}/",
        "title": "Fleet node terminal",
        "description": (
            "Interactive shell on one fleet node. Binary frames carry raw PTY bytes both ways, "
            "text frames carry JSON control messages.\n\nClose codes:\n" + codes
        ),
        "parameters": {"node_id": {"description": "Fleet node id (UUID)."}},
        "messages": {key: {"$ref": f"#/components/messages/{key}"} for key in MESSAGES},
    }


def operations() -> dict:
    def operation(action: str, title: str, *keys: str) -> dict:
        return {
            "action": action,
            "channel": {"$ref": f"#/channels/{CHANNEL}"},
            "title": title,
            "tags": [TAG],
            "messages": [{"$ref": f"#/channels/{CHANNEL}/messages/{key}"} for key in keys],
        }

    return {
        "terminal.send": operation("send", "fleet_terminal: input", "terminal.input", "terminal.resize"),
        "terminal.receive": operation(
            "receive", "fleet_terminal: output", "terminal.output", "terminal.exit", "terminal.error"
        ),
    }
