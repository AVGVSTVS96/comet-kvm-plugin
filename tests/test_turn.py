import aiohttp
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from comet_kvm import CometError, turn
from comet_kvm.config import Configuration
from comet_kvm.server import build_server

pytestmark = pytest.mark.anyio


async def test_abandoned_turn_keeps_input_out_until_quiet(comet, monkeypatch):
    url = comet.config["comets"]["lab"]["url"]
    now = 1000
    monkeypatch.setattr(turn, "time", lambda: now)
    async with turn.turn(url, "owner") as current:
        current.mark_attempt()
        # What another process would find if the writer died mid-request.
        in_flight = turn.record(url).read_bytes()
    turn.record(url).write_bytes(in_flight)
    with pytest.raises(CometError, match="No input sent"):
        async with turn.turn(url, "owner"):
            pytest.fail("The interrupted agent resumed too soon")
    now += turn.QUIET
    await comet.mcp.call_tool("type_text", {"comet": "lab", "text": "ok"})
    assert comet.received == "ok"


async def test_partial_turn_record_is_repaired_after_quiet(comet, monkeypatch):
    record = turn.record(comet.config["comets"]["lab"]["url"])
    record.write_text('{"agent":')
    now = record.stat().st_mtime
    monkeypatch.setattr(turn, "time", lambda: now)
    args = {"comet": "lab", "text": "ok"}
    with pytest.raises(ToolError, match="No input sent"):
        await comet.mcp.call_tool("type_text", args)
    assert comet.logins == 0
    now += turn.QUIET
    await comet.mcp.call_tool("type_text", args)
    await comet.mcp.call_tool("type_text", args)
    assert comet.received == "okok"


async def test_failed_login_leaves_the_keyboard_free(comet):
    comet.config["comets"]["lab"]["password"] = "wrong"
    other = build_server(Configuration.model_validate(comet.config))
    args = {"comet": "lab", "text": "ok"}
    async with other.settings.lifespan(other):
        with pytest.raises(ToolError, match="403.*No hardware action sent"):
            await other.call_tool("type_text", args)

    await comet.mcp.call_tool("type_text", args)
    assert comet.received == "ok"


async def test_busy_atx_leaves_the_keyboard_free(comet, other_agent):
    comet.atx["busy"] = True
    with pytest.raises(ToolError, match="no button pressed"):
        await comet.mcp.call_tool("press_atx", {"comet": "lab", "button": "reset"})
    await other_agent.call_tool("type_text", {"comet": "lab", "text": "ok"})
    assert comet.atx_posts == 0 and comet.received == "ok"


async def test_busy_atx_does_not_extend_or_clear_an_existing_turn(
    comet, other_agent, monkeypatch
):
    now = 1000
    monkeypatch.setattr(turn, "time", lambda: now)
    args = {"comet": "lab", "dy": 1}
    await comet.mcp.call_tool("scroll", args)
    now += turn.QUIET - 0.25
    comet.atx["busy"] = True
    with pytest.raises(ToolError, match="no button pressed"):
        await comet.mcp.call_tool("press_atx", {"comet": "lab", "button": "reset"})

    with pytest.raises(ToolError, match="Another agent"):
        await other_agent.call_tool("scroll", args)
    now += 0.25
    await other_agent.call_tool("scroll", args)
    assert [name for name, _ in comet.events] == ["mouse_wheel", "mouse_wheel"]


async def test_lost_atx_response_still_reserves_the_turn(comet, other_agent):
    comet.drop_atx = True
    args = {"comet": "lab", "button": "reset"}
    with pytest.raises(ToolError, match="observe before retrying"):
        await comet.mcp.call_tool("press_atx", args)
    with pytest.raises(ToolError, match="Another agent"):
        await other_agent.call_tool("press_atx", args)
    assert comet.atx_posts == 1


async def test_failed_websocket_write_is_uncertain_and_never_replayed(
    comet, other_agent, monkeypatch
):
    original = aiohttp.ClientWebSocketResponse.send_json

    async def lose_response(ws, message):
        await original(ws, message)
        if message["event_type"] == "mouse_wheel":
            raise TimeoutError

    monkeypatch.setattr(aiohttp.ClientWebSocketResponse, "send_json", lose_response)
    args = {"comet": "lab", "dy": 1}
    with pytest.raises(ToolError, match="observe before retrying"):
        await comet.mcp.call_tool("scroll", args)
    with pytest.raises(ToolError, match="Another agent"):
        await other_agent.call_tool("scroll", args)
    assert [name for name, _ in comet.events] == ["mouse_wheel"]
