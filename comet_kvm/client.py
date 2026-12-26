"""Comet protocol mechanics. One serialized session per configured endpoint."""

import asyncio
import json
import re
import socket
from contextlib import asynccontextmanager, suppress

import aiohttp
import anyio
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import DefaultResolver

from . import CometError
from .capture import capture
from .config import Endpoint
from .turn import agent, turn


async def _no_redirects(request, handler):
    # The control and video WebSocket handshakes follow redirects by default.
    # Keep both channels and all HTTP calls on the configured Comet.
    response = await handler(request)
    if 300 <= response.status < 400:
        response.close()
        raise CometError("Comet returned a redirect. Check the configured URL.")
    return response


class At(AbstractResolver):
    """Connect to another name or IP while TLS still verifies the URL's own name."""

    def __init__(self, address):
        self.address = address
        self.resolver = DefaultResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        found = await self.resolver.resolve(self.address, port, family)
        return [{**record, "hostname": host} for record in found]

    async def close(self):
        await self.resolver.close()


async def _finish_input(action):
    # asyncio.shield keeps the action running, but its caller can still be
    # cancelled. Hold the turn until the print or release finishes, even if
    # the caller is cancelled again.
    task = asyncio.create_task(action)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with anyio.CancelScope(shield=True):
            while not task.done():
                with suppress(asyncio.CancelledError, Exception):
                    await asyncio.shield(task)
        raise


class Comet:
    def __init__(self, endpoint: Endpoint, *, owner=None):
        self.endpoint = endpoint
        self.owner = owner or agent()
        self.lock = asyncio.Lock()
        self._turn = None
        self.http = None
        self.ws = None

    async def request(self, method, path, **kwargs):
        async with self.http.request(
            method, self.endpoint.url + path, **kwargs
        ) as response:
            if response.status != 200:
                raise CometError(f"Comet returned HTTP {response.status} for {path}")
            body = await response.json()
            if body.get("ok") is not True:
                raise CometError(f"Comet did not accept {path}")
            return body["result"]

    async def connect(self):
        await self.close()
        self.http = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                ssl=self.endpoint.tls_context(),
                resolver=At(self.endpoint.address) if self.endpoint.address else None,
            ),
            cookie_jar=aiohttp.DummyCookieJar(),
            middlewares=(_no_redirects,),
            timeout=aiohttp.ClientTimeout(total=60, connect=10),
        )
        try:
            result = await self.request(
                "POST",
                "/api/auth/login",
                data={
                    "user": self.endpoint.username,
                    "passwd": await self.endpoint.resolve_password(),
                },
            )
            token = result.get("token")
            if not isinstance(token, str) or not token:
                raise CometError(
                    "Login returned no session token; check credentials or two-factor authentication"
                )
            self.http.headers["Cookie"] = "auth_token=" + token
        except BaseException:
            await self.close()
            raise

    async def _control(self, *, stream=False):
        # kvmd clears held keys and buttons on both open and close. Only open
        # this channel under the endpoint lock and close it before unlocking.
        self.ws = await self.http.ws_connect(
            self.endpoint.url + "/api/ws",
            params={"stream": "true" if stream else "false"},
            max_msg_size=16 * 1024 * 1024,
        )
        await self.fence()

    async def _close_control(self):
        if self.ws is not None:
            ws, self.ws = self.ws, None
            await ws.close()

    def _mark_attempt(self):
        # A lost response cannot tell us whether the hardware acted.
        if self._turn is None:
            raise RuntimeError("Hardware input requires a turn")
        self._turn.mark_attempt()

    async def write(self, path, **kwargs):
        self._mark_attempt()
        return await self.request("POST", path, **kwargs)

    async def send(self, kind, event):
        # Never let a local state-file error prevent key or button release.
        if event.get("state") is not False:
            self._mark_attempt()
        await self.ws.send_json({"event_type": kind, "event": event})

    async def fence(self):
        # Only one operation uses this socket. Its pong acknowledges dispatch,
        # not the effect of the preceding messages on the attached computer.
        async with asyncio.timeout(5):
            await self.ws.send_json({"event_type": "ping", "event": {}})
            async for message in self.ws:
                if message.type == aiohttp.WSMsgType.TEXT:
                    kind = json.loads(message.data).get("event_type")
                    if kind == "pong":
                        return
                    if kind == "kickout":
                        break
        raise CometError("Comet control connection closed before acknowledgement")

    async def close(self):
        await self._close_control()
        if self.http:
            if "Cookie" in self.http.headers:
                with suppress(Exception):
                    await self.request(
                        "POST",
                        "/api/auth/logout",
                        timeout=aiohttp.ClientTimeout(total=3),
                    )
            await self.http.close()
        self.ws = self.http = None

    @asynccontextmanager
    async def operation(self, *, mutation=False):
        # The turn is taken outside the try: a refused turn sent nothing.
        async with (
            self.lock,
            turn(self.endpoint.url, self.owner, mutation=mutation) as current,
        ):
            self._turn = current
            try:
                if self.http is None:
                    await self.connect()
                else:
                    try:
                        await self.request("GET", "/api/auth/check")
                    except (CometError, aiohttp.ClientError, TimeoutError):
                        await self.connect()  # Before any input or power action.
                try:
                    yield self
                finally:
                    with anyio.CancelScope(shield=True):
                        await self._close_control()
            except BaseException as error:
                with anyio.CancelScope(shield=True):
                    await self.close()
                if isinstance(error, asyncio.CancelledError):
                    raise
                if isinstance(error, aiohttp.ServerFingerprintMismatch):
                    detail = "Comet certificate does not match cert_sha256. Verify the device before changing the pin."
                elif isinstance(error, aiohttp.ClientConnectorCertificateError):
                    detail = "Comet certificate rejected. Check the hostname and CA. For a factory certificate, verify cert_sha256 as described in the README under HTTPS, then restart the MCP server."
                else:
                    detail = (
                        str(error)
                        if isinstance(error, CometError)
                        else type(error).__name__
                    )
                if current is not None:
                    if current.attempted:
                        detail += " Action may have partially completed; observe before retrying."
                    else:
                        detail += " No hardware action sent."
                raise CometError(detail) from None
            finally:
                self._turn = None

    async def screenshot(self, max_width):
        try:
            return await capture(
                self.http,
                self.endpoint.url,
                max_width,
                start_stream=lambda: self._control(stream=True),
            )
        except TimeoutError:
            raise CometError(
                "No display frame arrived in time. Video may be changing modes; "
                "retry observation, then check power and HDMI signal."
            ) from None

    async def type_text(self, text, keymap=None):
        # kvmd can keep printing after disconnect. Limit what's in flight and
        # give cancellation a chance before Enter can submit a line.
        for batch in re.findall(r"[^\n]{1,8}|\n", text):
            await anyio.lowlevel.checkpoint()
            await _finish_input(self._print(batch, keymap or self.endpoint.keymap))

    async def _print(self, text, keymap):
        await self.write(
            "/api/hid/print",
            params={"limit": "0", "keymap": keymap, "slow": "true"},
            data=text.encode(),
            headers={"Content-Type": "text/plain; charset=utf-8"},
            timeout=aiohttp.ClientTimeout(total=15, connect=10),
        )

    async def _release(self, kind, events):
        # Give every release a share of the cleanup window. A stalled key-up
        # must not cost us the opportunity to release the modifiers.
        complete = True
        for event in reversed(events):
            try:
                async with asyncio.timeout(3 / len(events)):
                    await self.send(kind, {**event, "state": False})
            except (aiohttp.ClientError, OSError):
                complete = False
            await asyncio.sleep(0.005)
        return complete

    async def keys(self, keys, hold_ms):
        await self._control()
        releases = []
        try:
            for key in keys:
                # Track before sending: a failed press may still have landed.
                releases.append({"key": key, "finish": True})
                await self.send("key", {"key": key, "state": True, "finish": False})
                await asyncio.sleep(0.005)
            await asyncio.sleep(hold_ms / 1000)
        finally:
            released = await _finish_input(self._release("key", releases))
        if not released:
            raise CometError("Key release unconfirmed. Check for held keys.")
        await self.fence()

    async def move(self, x, y, mode):
        state = await self.request("GET", "/api/hid")
        output = "usb" if mode == "absolute" else "usb_rel"
        mouse = state.get("mouse", {})
        if mouse.get("outputs", {}).get("active") != output:
            if output not in mouse.get("outputs", {}).get("available", []):
                raise CometError("Requested mouse mode is not supported by this Comet")
            await self.write("/api/hid/set_params", params={"mouse_output": output})
            for _ in range(20):
                await asyncio.sleep(0.1)
                state = await self.request("GET", "/api/hid")
                if state.get("mouse", {}).get("outputs", {}).get("active") == output:
                    break
            else:
                raise CometError("Mouse mode did not become ready")
        await self._control()
        if mode == "absolute":
            await self.send(
                "mouse_move",
                {
                    "to": {
                        "x": round(x * 65535 - 32768),
                        "y": round(y * 65535 - 32768),
                    }
                },
            )
        else:
            await self.send(
                "mouse_relative", {"delta": {"x": int(x), "y": int(y)}, "squash": False}
            )
        await self.fence()

    async def click(self, button, count):
        await self._control()
        for _ in range(count):
            try:
                await self.send("mouse_button", {"button": button, "state": True})
                await asyncio.sleep(0.04)
            finally:
                released = await _finish_input(
                    self._release("mouse_button", [{"button": button}])
                )
            if not released:
                raise CometError("Mouse button release unconfirmed.")
            await asyncio.sleep(0.05)
        await self.fence()

    async def scroll(self, dx, dy):
        await self._control()
        await self.send("mouse_wheel", {"delta": {"x": dx, "y": dy}, "squash": False})
        await self.fence()
