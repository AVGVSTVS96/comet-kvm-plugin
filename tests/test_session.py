"""Pass real observations between stdio MCP and one-shot commands."""

import asyncio
import json
import sys

import pytest
from aiohttp import test_utils
from conftest import FakeComet
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.anyio


@pytest.fixture
def server(comet, tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps(comet.config))
    # Share turn records, but no inherited agent or thread ID.
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "comet_kvm.server", "--config", str(config)],
        env={"XDG_STATE_HOME": str(tmp_path / "state")},
    )


@pytest.fixture
async def mcp(server):
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        yield client


async def cli(server, tool, args, *flags, stdin=None, start_new_session=False):
    process = await asyncio.create_subprocess_exec(
        server.command,
        *server.args,
        "call",
        tool,
        json.dumps(args),
        *flags,
        env=server.env,
        start_new_session=start_new_session,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate(stdin)
    return process.returncode, out.decode(), err.decode()


async def type_secret(server, shot):
    image, handoff = shot.content
    assert image.type == "image" and handoff.text.startswith("--session ")
    flags = [*handoff.text.split(), "--stdin", "text"]
    code, out, err = await cli(
        server,
        "type_text",
        {"comet": "lab"},
        *flags,
        stdin=b"hidden\n",
        start_new_session=True,
    )
    assert "hidden" not in out + err
    return code, err


@pytest.mark.parametrize("destination", ["missing", "directory"])
async def test_no_session_without_saved_image(server, tmp_path, destination):
    flags = ["--out", str(tmp_path)] if destination == "directory" else []
    code, out, err = await cli(server, "screenshot", {"comet": "lab"}, *flags)
    assert code == 1 and "--session" not in out + err
    assert "Traceback" not in err and "screenshot" in err


async def test_mcp_to_cli_and_back_keeps_the_turn(comet, server, mcp):
    before = await mcp.call_tool("type_text", {"comet": "lab", "text": "a"})
    assert not before.isError
    shot = await mcp.call_tool("screenshot", {"comet": "lab", "for_cli": True})
    code, err = await type_secret(server, shot)
    assert code == 0, err
    after = await mcp.call_tool("type_text", {"comet": "lab", "text": "b"})
    assert not after.isError and comet.received == "ahiddenb"


async def test_remapped_name_rejected_before_login(comet, server, mcp, tmp_path):
    shot = await mcp.call_tool("screenshot", {"comet": "lab", "for_cli": True})
    replacement = FakeComet()
    async with test_utils.TestServer(replacement.app()) as other:
        comet.config["comets"]["lab"]["url"] = str(other.make_url("/"))
        (tmp_path / "config.json").write_text(json.dumps(comet.config))
        code, err = await type_secret(server, shot)
        assert code and "does not match" in err
        assert replacement.logins == 0 and comet.logins == 1
        assert not replacement.events and not comet.events


async def test_cli_rejects_a_different_turn_directory(comet, server, mcp, tmp_path):
    shot = await mcp.call_tool("screenshot", {"comet": "lab", "for_cli": True})
    server.env["XDG_STATE_HOME"] = str(tmp_path / "other")
    code, err = await type_secret(server, shot)
    assert code and "XDG_STATE_HOME" in err
    assert comet.logins == 1 and not comet.events


async def test_same_url_with_changed_address_or_layout(comet, server, mcp, tmp_path):
    config = tmp_path / "config.json"
    lab = comet.config["comets"]["lab"]
    lab["url"] = lab["url"].replace("127.0.0.1", "comet.invalid")
    lab["address"] = "127.0.0.1"
    config.write_text(json.dumps(comet.config))
    shot = await mcp.call_tool("screenshot", {"comet": "lab", "for_cli": True})
    for edit in ({"address": "localhost"}, {"keymap": "fr"}):
        config.write_text(json.dumps({"comets": {"lab": lab | edit}}))
        code, err = await type_secret(server, shot)
        assert code and "does not match" in err
        assert comet.logins == 1 and not comet.events


async def test_independent_commands_in_one_os_session_take_turns(comet, server):
    lab = {"comet": "lab"}
    power = lab | {"button": "power"}
    code, _, err = await cli(server, "press_atx", power)
    assert code and "--session" in err and comet.logins == 0
    code, out, first = await cli(server, "power_state", lab)
    assert code == 0 and json.loads(out) == comet.atx
    code, _, err = await cli(server, "press_atx", power, *first.split())
    assert code == 0, err
    code, _, second = await cli(server, "power_state", lab)
    assert code == 0 and second != first
    code, _, err = await cli(server, "press_atx", power, *second.split())
    assert code and "Another agent" in err and comet.atx_posts == 1
