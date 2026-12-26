import subprocess
import sys

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

SECRET = "private-canary"


@pytest.mark.anyio
async def test_mcp_rejects_unknown_fields_before_any_hardware_action(comet):
    async with create_connected_server_and_client_session(comet.mcp) as client:
        tools = (await client.list_tools()).tools
        click = await client.call_tool("click_mouse", {"comet": "lab", "x": 0, "y": 0})
        power = await client.call_tool(
            "press_atx", {"comet": "lab", "button": "power", "dry_run": True}
        )
    assert comet.logins == 0 and comet.atx_posts == 0 and not comet.events
    assert click.isError and {"x", "y"}.issubset(click.content[0].text.splitlines())
    assert power.isError and "dry_run" in power.content[0].text
    assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments, reason",
    [
        ({"text": SECRET}, "Field required"),
        ({"comet": "lab", "text": SECRET * 100}, "1024"),
        ({"comet": "lab", "text": "ok", "typo": SECRET}, "typo"),
    ],
)
async def test_mcp_errors_omit_values(comet, arguments, reason):
    async with create_connected_server_and_client_session(comet.mcp) as client:
        result = await client.call_tool("type_text", arguments)
    assert result.isError and reason in result.content[0].text
    assert SECRET not in result.model_dump_json()
    assert comet.logins == 0


@pytest.mark.parametrize(
    "arguments, stdin, reason",
    [
        ("{}", SECRET, "Field required"),
        ('{"comet":"lab"}', SECRET * 100, "1024"),
        ("[]", SECRET, "JSON object"),
        ("{", SECRET, "JSON object"),
    ],
)
def test_cli_errors_omit_stdin(tmp_path, arguments, stdin, reason):
    config = tmp_path / "config.json"
    config.write_text('{"comets":{}}')
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "comet_kvm.server",
            "--config",
            str(config),
            "call",
            "type_text",
            arguments,
            "--stdin",
            "text",
        ],
        input=stdin + "\n",
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0 and reason in result.stderr
    assert SECRET not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
