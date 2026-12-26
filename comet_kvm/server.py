"""Primitive hardware tools, shared by Codex and Claude Code."""

import argparse
import asyncio
import base64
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
from .config import load_config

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


def build_server(config=None, *, config_path=None):
    clients = None

    def configured():
        # Allow discovery before setup. Once loaded, keep names bound to the
        # same devices until restart, even if the config is edited mid-task.
        nonlocal clients
        if clients is None:
            endpoints = (config or load_config(config_path)).comets
            clients = {name: Comet(endpoint) for name, endpoint in endpoints.items()}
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
            "GL.iNet Comet is a physical HDMI/USB KVM: observe a computer's display and send "
            "keyboard/mouse input even in BIOS, boot menus, installers, or a failed OS. "
            "An attached ATX accessory operates its physical power/reset buttons. "
            "List configured Comets; explicitly name the intended Comet in every operation. "
            "Observe screenshots directly, act in small steps, then observe again. "
            "Input reaches the focused remote application; successful delivery is not proof of its effect. "
            "The server attempts key and button release even on cancellation. "
            "An uncertain action is never automatically replayed. Power/reset may lose unsaved data."
        ),
    )

    def target(comet):
        client = configured().get(comet)
        if client is None:
            raise ValueError("Unknown Comet; use list_comets for configured names")
        return client

    @mcp.tool(annotations=READ)
    def list_comets() -> list[str]:
        """List configured Comet names without connecting or exposing credentials."""
        return list(configured())

    @mcp.tool(annotations=READ)
    async def screenshot(
        comet: str, max_width: Annotated[int, Field(ge=320, le=3840)] = 1600
    ) -> Image:
        """Observe the HDMI display as a JPEG. Resize preserves aspect ratio; 3840 is useful for small text.
        A blank/no-signal picture does not establish whether the computer is powered off.
        """
        async with target(comet).operation() as client:
            return Image(data=await client.screenshot(max_width), format="jpeg")

    @mcp.tool(annotations=WRITE)
    async def type_text(
        comet: str, text: Annotated[str, Field(min_length=1, max_length=1024)]
    ) -> str:
        """Type text via USB keyboard using the Comet's configured keymap; remote layout must match.
        Accepts printable ASCII, tab, and newline (which presses Enter). Does not append Enter.
        Unsupported characters are rejected before any input. This is typing, not clipboard paste.
        """
        if any(not (32 <= ord(c) <= 126 or c in "\t\n") for c in text):
            raise ValueError(
                "Only printable ASCII, tab, and newline are supported; no input sent"
            )
        async with target(comet).operation(mutation=True) as client:
            await client.write(
                "/api/hid/print",
                params={
                    "limit": "0",
                    "keymap": client.endpoint.keymap,
                    "slow": "true",
                },
                data=text.encode(),
                headers={"Content-Type": "text/plain; charset=utf-8"},
            )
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
        """Click at the current remote pointer location. Move first to target a position. Use count=2 to double-click."""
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
            await client.send(
                "mouse_wheel", {"delta": {"x": dx, "y": dy}, "squash": False}
            )
            await client.fence()
        return "Scroll sent."

    @mcp.tool(annotations=READ)
    async def power_state(comet: str) -> dict:
        """Read ATX availability, busy state, and motherboard power LED. Requires a wired ATX accessory.
        These signals do not establish OS health or successful boot.
        """
        async with target(comet).operation() as client:
            return await client.request("GET", "/api/atx")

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
    # Reject ignored options like dry_run and keep typed secrets out of errors.
    for tool in mcp._tool_manager.list_tools():
        model = tool.fn_metadata.arg_model
        model.model_config.update(extra="forbid", hide_input_in_errors=True)
        model.model_rebuild(force=True)
        tool.parameters = model.model_json_schema(by_alias=True)

    return mcp


async def call(mcp, tool, arguments, out):
    async with mcp.settings.lifespan(mcp):  # Closes sessions like shutdown.
        try:
            result = await mcp.call_tool(tool, arguments)
        except ToolError as error:
            return str(error)
    for block in result[0] if isinstance(result, tuple) else result:
        if block.type == "text":
            print(block.text)
        elif not out:
            return "This tool returns an image; pass --out FILE"
        else:
            Path(out).write_bytes(base64.b64decode(block.data))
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
        help="Read this argument from standard input, keeping a secret out of argv; "
        "one trailing newline is dropped, so a piped secret is typed without Enter",
    )
    once.add_argument("--out", metavar="FILE", help="Write an image result here")
    args = parser.parse_args()
    mcp = build_server(config_path=args.config)
    if args.command is None:
        return mcp.run()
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
