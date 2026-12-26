import asyncio
from contextlib import asynccontextmanager

import anyio
import pytest
from aiohttp import web
from conftest import FakeComet, ok

from comet_kvm import CometError
from comet_kvm.client import Comet
from comet_kvm.config import Endpoint

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def keyboard(fake):
    # Unlike TestServer, kvmd's aiohttp defaults keep printing on disconnect.
    runner = web.AppRunner(fake.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    port = runner.addresses[0][1]
    client = Comet(Endpoint(url=f"http://127.0.0.1:{port}", password="secret"))

    async def type_text(text):
        async with client.operation(mutation=True):
            await client.type_text(text)

    try:
        yield type_text
    finally:
        await client.close()
        await runner.cleanup()


@pytest.mark.parametrize("cancel", ["asyncio", "anyio"])
async def test_cancel_finishes_only_the_current_batch_before_next_input(cancel):
    fake = FakeComet()
    scope = anyio.CancelScope()

    async with keyboard(fake) as type_text:

        async def first():
            with scope, pytest.raises(asyncio.CancelledError):
                await type_text("a" * 32 + "\n")

        async with asyncio.timeout(5):
            task = asyncio.create_task(first())
            while not fake.received:
                await asyncio.sleep(0.005)
            if cancel == "anyio":
                scope.cancel()
            else:
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()  # Even a second cancellation must leave the POST intact.
            await task
            [(_, submitted)] = fake.events
            assert fake.received == submitted and len(submitted) <= 8
            await type_text("B")
            assert fake.received == submitted + "B"


async def test_lost_batch_acknowledgement_stops_before_enter():
    fake = FakeComet()

    async def drop_response(request):
        await FakeComet.print(fake, request)
        request.transport.close()
        return ok()

    fake.print = drop_response
    async with keyboard(fake) as type_text:
        with pytest.raises(CometError, match="observe before retrying"):
            await type_text("run\n")
    assert fake.events == [("print", "run")]
    assert fake.received == "run"


async def test_second_cancel_during_key_up_still_releases_modifiers(comet, monkeypatch):
    send = Comet.send

    async def cancel_on_a(client, kind, event):
        await send(client, kind, event)
        if event.get("key") == "KeyA":
            task.cancel()  # Once on A down, again on A up.

    monkeypatch.setattr(Comet, "send", cancel_on_a)
    keys = ["ControlLeft", "AltLeft", "KeyA"]
    task = asyncio.create_task(
        comet.mcp.call_tool("press_keys", {"comet": "lab", "keys": keys})
    )
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [(event["key"], event["state"]) for _, event in comet.events] == [
        ("ControlLeft", True),
        ("AltLeft", True),
        ("KeyA", True),
        ("KeyA", False),
        ("AltLeft", False),
        ("ControlLeft", False),
    ]
