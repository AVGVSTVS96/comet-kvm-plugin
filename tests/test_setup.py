"""First launch through the installed server's stdio interface."""

import json
import sys
import tomllib
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_plugin_versions_match_package():
    root = Path(__file__).resolve().parents[1]
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    for manifest in (
        "plugin.json",
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
    ):
        assert json.loads((root / manifest).read_text())["version"] == version, manifest


@pytest.mark.anyio
async def test_install_before_configuration(tmp_path):
    path = tmp_path / "config.json"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "comet_kvm.server", "--config", str(path)],
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        assert len((await session.list_tools()).tools) == 9
        missing = await session.call_tool("list_comets", {})
        assert missing.isError and "--config" in missing.content[0].text

        path.write_text('{"comets":{"lab":{"password":"private-canary"}}}')
        invalid = await session.call_tool("screenshot", {"comet": "lab"})
        assert invalid.isError and "comets.lab.url" in invalid.content[0].text
        assert "private-canary" not in invalid.model_dump_json()

        lab = {"url": "https://lab.invalid", "password": "private-canary"}
        path.write_text(json.dumps({"comets": {"lab": lab}}))
        names = await session.call_tool("list_comets", {})
        assert not names.isError and names.structuredContent == {"result": ["lab"]}
        assert "private-canary" not in names.model_dump_json()

        # Never silently retarget a running session when the file changes.
        path.write_text(json.dumps({"comets": {"replacement": lab}}))
        again = await session.call_tool("list_comets", {})
        assert again.structuredContent == names.structuredContent
