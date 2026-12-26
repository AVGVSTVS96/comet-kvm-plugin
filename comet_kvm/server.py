"""Primitive hardware tools, shared by Codex and Claude Code."""

import argparse
import asyncio
import base64
import hashlib
import json
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import CometError
from .client import Comet
from .config import Keymap, load_config
from .turn import agent, record

READ = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
)
WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
)

SPECIAL_KEYS = {
    "Enter",
    "Escape",
    "Backspace",
    "Tab",
    "Space",
    "Minus",
    "Equal",
    "BracketLeft",
    "BracketRight",
    "Backslash",
    "Semicolon",
    "Quote",
    "Backquote",
    "Comma",
    "Period",
    "Slash",
    "CapsLock",
    "PrintScreen",
    "ScrollLock",
    "Pause",
    "Insert",
    "Home",
    "PageUp",
    "Delete",
    "End",
    "PageDown",
    "NumLock",
    "ContextMenu",
    "NumpadDivide",
    "NumpadMultiply",
    "NumpadSubtract",
    "NumpadAdd",
    "NumpadEnter",
    "NumpadDecimal",
}
MODIFIERS = {
    side + hand
    for side in ("Control", "Shift", "Alt", "Meta")
    for hand in ("Left", "Right")
}


def _session(name, client):
    # A CLI call reloads the config. Bind it to the same named endpoint and
    # owner as the observation. This is a mix-up check, not authentication.
    endpoint = client.endpoint
    target = json.dumps(
        [
            client.owner,
            name,
            endpoint.url,
            endpoint.address,
            endpoint.username,
            endpoint.ca_file,
            endpoint.cert_sha256,
            endpoint.keymap,
            str(record(endpoint.url).resolve()),
        ]
    )
    return client.owner + "." + hashlib.sha256(target.encode()).hexdigest()[:16]


def build_server(config=None, *, config_path=None, cli_session=None):
    clients = None
    owner = cli_session.split(".", 1)[0] if cli_session else agent()

    def configured():
        # Allow discovery before setup. Once loaded, keep names bound to the
        # same devices until restart, even if the config is edited mid-task.
        nonlocal clients
        if clients is None:
            endpoints = (config or load_config(config_path)).comets
            clients = {
                name: Comet(endpoint, owner=owner)
                for name, endpoint in endpoints.items()
            }
        return clients

    @asynccontextmanager
    async def lifespan(_):
        try:
            yield
        finally:
            if clients:
                await asyncio.gather(*(client.close() for client in clients.values()))

    mcp = FastMCP(
        "comet-kvm",
        lifespan=lifespan,
        instructions=(
            "A GL.iNet Comet connects to a physical computer's display, keyboard and mouse. "
            "Use it when SSH fails or you need to see the boot or login screen. "
            "List Comets and name the intended one on each call. Inspect the screen and "
            "focus before input. Verify the effect after each action. "
            "Never repeat uncertain input blindly. An ATX reset or forced shutdown can lose data."
        ),
    )

    def target(comet, *, read=False):
        client = configured().get(comet)
        if client is None:
            raise ValueError("Unknown Comet; use list_comets for configured names")
        if cli_session is not None:
            if not cli_session and not read:
                raise ValueError(
                    "CLI input and power actions need --session from a screenshot "
                    "or power_state call. No action sent."
                )
            if cli_session and cli_session != _session(comet, client):
                raise ValueError(
                    "Session does not match this Comet or its local state directory. "
                    "No action sent. Check the target and XDG_STATE_HOME, then take a new screenshot."
                )
        return client

    @mcp.tool(annotations=READ)
    def list_comets() -> list[str]:
        """List configured Comet names without connecting or exposing credentials."""
        return list(configured())

    @mcp.tool(annotations=READ, structured_output=False)
    async def screenshot(
        comet: str,
        max_width: Annotated[int, Field(ge=320, le=3840)] = 1600,
        for_cli: bool = False,
    ) -> Image | list[Image | str]:
        """Observe the HDMI display as a JPEG. Resize preserves aspect ratio; 3840 is useful for small text.
        A blank/no-signal picture does not establish whether the computer is powered off.
        Set for_cli to include --session for a follow-up shell command on this Comet.
        """
        async with target(comet, read=True).operation() as client:
            image = Image(data=await client.screenshot(max_width), format="jpeg")
        if for_cli or cli_session is not None:
            return [image, "--session " + _session(comet, client)]
        return image

    @mcp.tool(annotations=WRITE)
    async def type_text(
        comet: str,
        text: Annotated[str, Field(min_length=1, max_length=1024)],
        keymap: Keymap | None = None,
    ) -> str:
        """Type printable ASCII, tab, and newline (Enter). Does not append Enter.
        Match the current screen's layout. Set keymap to override this Comet's default for one call.
        After cancellation a short batch may still arrive. Check the screen before continuing.
        """
        if any(not (32 <= ord(c) <= 126 or c in "\t\n") for c in text):
            raise ValueError(
                "Only printable ASCII, tab, and newline are supported; no input sent"
            )
        async with target(comet).operation(mutation=True) as client:
            await client.type_text(text, keymap)
        return "Text sent once; observe the remote result."

    @mcp.tool(annotations=WRITE)
    async def press_keys(
        comet: str,
        keys: Annotated[list[str], Field(min_length=1, max_length=6)],
        hold_ms: Annotated[int, Field(ge=25, le=2000)] = 50,
    ) -> str:
        """Press and release one key or chord, modifiers first, e.g. [\"ControlLeft\", \"KeyC\"].
        Uses DOM codes: KeyA..KeyZ, Digit0..Digit9, F1..F12, ArrowUp/Down/Left/Right,
        Enter, Escape, Delete, Tab, Space, navigation/punctuation/numpad keys, and
        Control/Shift/Alt/Meta followed by Left or Right. A hold can cause OS auto-repeat.
        If disconnected, check for held keys before continuing.
        """
        if len(set(keys)) != len(keys) or any(
            key not in SPECIAL_KEYS | MODIFIERS
            and not re.fullmatch(
                r"Key[A-Z]|Digit[0-9]|Numpad[0-9]|F(?:[1-9]|1[0-2])|Arrow(?:Up|Down|Left|Right)",
                key,
            )
            for key in keys
        ):
            raise ValueError("Invalid or duplicate DOM key code; no input sent")
        if any(key not in MODIFIERS for key in keys[:-1]):
            raise ValueError("A chord contains modifiers followed by one key")
        async with target(comet).operation(mutation=True) as client:
            await client.keys(keys, hold_ms)
        return "Keys sent and released; observe the remote result."

    @mcp.tool(annotations=WRITE)
    async def move_mouse(
        comet: str,
        x: float,
        y: float,
        mode: Literal["absolute", "relative"] = "absolute",
    ) -> str:
        """Move without clicking. Absolute: x,y in [0,1], (0,0) top-left, (1,1) bottom-right.
        Relative: integer USB deltas [-127,127], positive right/down; OS acceleration applies.
        Selects the matching Comet mouse output automatically; relative helps older BIOSes.
        """
        if mode == "absolute" and not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError("Absolute coordinates must be between 0 and 1")
        if mode == "relative" and not all(
            -127 <= n <= 127 and n == int(n) for n in (x, y)
        ):
            raise ValueError("Relative deltas must be integers between -127 and 127")
        async with target(comet).operation(mutation=True) as client:
            await client.move(x, y, mode)
        return "Mouse movement sent."

    @mcp.tool(annotations=WRITE)
    async def click_mouse(
        comet: str,
        button: Literal["left", "middle", "right"] = "left",
        count: Annotated[int, Field(ge=1, le=2)] = 1,
    ) -> str:
        """Click at the current pointer. Use move_mouse first to target a position.
        Use count=2 to double-click.
        """
        async with target(comet).operation(mutation=True) as client:
            await client.click(button, count)
        return "Mouse click sent and released."

    @mcp.tool(annotations=WRITE)
    async def scroll(
        comet: str,
        dx: Annotated[int, Field(ge=-127, le=127)] = 0,
        dy: Annotated[int, Field(ge=-127, le=127)] = 0,
    ) -> str:
        """Send USB wheel steps: positive dy is wheel-up, positive dx wheel-right.
        Remote OS natural-scrolling preferences determine actual content movement.
        """
        async with target(comet).operation(mutation=True) as client:
            await client.scroll(dx, dy)
        return "Scroll sent."

    @mcp.tool(annotations=READ)
    async def power_state(comet: str) -> dict:
        """Read ATX availability, busy state, and motherboard power LED. Requires a wired ATX accessory.
        These signals do not establish OS health or successful boot.
        """
        async with target(comet, read=True).operation() as client:
            state = await client.request("GET", "/api/atx")
        if cli_session is not None:
            print("--session", _session(comet, client), file=sys.stderr)
        return state

    @mcp.tool(annotations=WRITE)
    async def press_atx(
        comet: str, button: Literal["power", "power_long", "reset"]
    ) -> str:
        """Operate a physical ATX button once. power: short press (power-on or OS-configured action).
        power_long: forced power-off. reset: hardware reset. The latter two can lose data.
        Read power_state first. Returns acknowledgement, not completed shutdown/boot; observe afterward.
        """
        async with target(comet).operation(mutation=True) as client:
            state = await client.request("GET", "/api/atx")
            if state.get("enabled") and not state.get("busy"):
                await client.write("/api/atx/click", params={"button": button})
                return "ATX button acknowledged once; observe power state and display."
        # A busy device still has a usable session.
        raise CometError("ATX unavailable or busy; no button pressed")

    # FastMCP generates a Pydantic model per tool and caches its schema.
    # Reject invented options like dry_run and booleans passed as coordinates.
    # Hide values even when a missing field would echo the whole request.
    for tool in mcp._tool_manager.list_tools():
        model = tool.fn_metadata.arg_model
        model.model_config.update(
            extra="forbid", strict=True, hide_input_in_errors=True
        )
        model.model_rebuild(force=True)
        tool.parameters = model.model_json_schema(by_alias=True)

    return mcp


async def call(mcp, tool, arguments, out):
    if tool == "screenshot" and not out:
        return "Pass --out FILE to save the screenshot"
    async with mcp.settings.lifespan(mcp):  # Closes sessions like shutdown.
        try:
            result = await mcp.call_tool(tool, arguments)
        except ToolError as error:
            return str(error)
    for block in result[0] if isinstance(result, tuple) else result:
        if block.type == "text":
            print(block.text, file=sys.stderr if tool == "screenshot" else sys.stdout)
        elif not out:
            return "This tool returns an image; pass --out FILE"
        else:
            try:
                Path(out).write_bytes(base64.b64decode(block.data))
            except OSError as error:
                return f"Cannot save screenshot: {error.strerror}"
            print(f"Wrote {out}")


def main():
    parser = argparse.ArgumentParser(
        description="Comet KVM MCP server (stdio), or one tool call with `call`"
    )
    parser.add_argument(
        "--config",
        help="JSON configuration; defaults to COMET_KVM_CONFIG or ~/.config/comet-kvm/config.json",
    )
    once = parser.add_subparsers(dest="command").add_parser(
        "call", help="Call one tool and exit, for agents without an MCP client"
    )
    once.add_argument("tool")
    once.add_argument("arguments", nargs="?", default="{}", help="Arguments as JSON")
    once.add_argument(
        "--stdin",
        metavar="ARGUMENT",
        help="Read one argument from stdin. One trailing newline is dropped. "
        "For type_text, any remaining newline presses Enter.",
    )
    once.add_argument(
        "--session",
        default="",
        help="Use the session printed by screenshot or power_state. Required for input and power actions.",
    )
    once.add_argument("--out", metavar="FILE", help="Write an image result here")
    args = parser.parse_args()
    if args.command is None:
        return build_server(config_path=args.config).run()
    if args.session and not re.fullmatch(r"[0-9a-f]{16}\.[0-9a-f]{16}", args.session):
        once.error("Use --session from a screenshot or power_state call")
    mcp = build_server(config_path=args.config, cli_session=args.session)
    try:
        arguments = json.loads(args.arguments)
    except json.JSONDecodeError as error:
        once.error(
            f"Expected a JSON object at line {error.lineno}, column {error.colno}"
        )
    if not isinstance(arguments, dict):
        once.error("Tool arguments must be a JSON object")
    if args.stdin:
        arguments[args.stdin] = sys.stdin.read().removesuffix("\n")
    sys.exit(asyncio.run(call(mcp, args.tool, arguments, args.out)))


if __name__ == "__main__":
    main()
