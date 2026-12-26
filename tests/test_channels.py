import asyncio

import pytest
from aiohttp import test_utils, web
from conftest import FakeComet
from mcp.server.fastmcp.exceptions import ToolError

from comet_kvm.config import Configuration
from comet_kvm.server import build_server

pytestmark = pytest.mark.anyio


class ChannelComet(FakeComet):
    cold = False

    async def ws(self, request):
        stream = request.query.get("stream", "true")
        self.events.append(("open", stream))
        if stream == "true":
            self.cold = False
        try:
            return await super().ws(request)
        finally:
            self.events.append(("close", stream))

    async def snapshot(self, request):
        self.events.append(("snapshot", 503 if self.cold else 200))
        if self.cold:
            raise web.HTTPServiceUnavailable()
        return await super().snapshot(request)


@pytest.fixture
async def lab():
    fake = ChannelComet()
    async with test_utils.TestServer(fake.app()) as server:
        endpoint = {"url": str(server.make_url("/")), "password": "secret"}
        config = Configuration(comets={"lab": endpoint})
        owner = build_server(config)
        async with owner.settings.lifespan(owner):
            yield fake, owner, config


async def test_warm_snapshot_atx_and_typing_need_no_control_socket(lab):
    fake, owner, _ = lab
    await owner.call_tool("screenshot", {"comet": "lab"})
    await owner.call_tool("power_state", {"comet": "lab"})
    await owner.call_tool("press_atx", {"comet": "lab", "button": "power"})
    await owner.call_tool("type_text", {"comet": "lab", "text": "ok"})
    assert fake.atx_posts == 1
    assert fake.events == [("snapshot", 200), ("print", "ok")]


async def test_cold_snapshot_waits_for_held_key_without_taking_the_turn(lab):
    fake, owner, config = lab
    fake.cold = True
    observer = build_server(config)
    async with observer.settings.lifespan(observer), asyncio.timeout(5):
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(
                owner.call_tool(
                    "press_keys", {"comet": "lab", "keys": ["KeyA"], "hold_ms": 250}
                )
            )
            while not any(kind == "key" for kind, _ in fake.events):
                await asyncio.sleep(0.005)
            await observer.call_tool("screenshot", {"comet": "lab"})

        # The HTTP probe can safely overlap a key hold. The control sockets
        # cannot, and both must close before either MCP server shuts down.
        assert fake.events.count(("snapshot", 503)) == 1
        assert [event for event in fake.events if event != ("snapshot", 503)] == [
            ("open", "false"),
            ("key", {"key": "KeyA", "state": True, "finish": False}),
            ("key", {"key": "KeyA", "state": False, "finish": True}),
            ("close", "false"),
            ("open", "true"),
            ("snapshot", 200),
            ("close", "true"),
        ]
        with pytest.raises(ToolError, match="Another agent"):
            await observer.call_tool("type_text", {"comet": "lab", "text": "no"})
