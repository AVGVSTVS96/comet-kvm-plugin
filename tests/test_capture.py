import asyncio
import base64
import io
from fractions import Fraction

import av
import pytest
from aiohttp import web
from mcp.server.fastmcp.exceptions import ToolError
from PIL import Image

from comet_kvm import capture

pytestmark = pytest.mark.anyio


def h264(*colors):
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = size = (640, 320)
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 30)
    encoder.options = {"tune": "zerolatency"}
    for color in colors:
        [packet] = encoder.encode(
            av.VideoFrame.from_image(Image.new("RGB", size, color))
        )
        yield bytes([1, packet.is_keyframe]) + bytes(packet)


async def start_video(request, fmt="h264"):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    await ws.send_json({"event_type": "media", "event": {"video": {fmt: {}}}})
    assert await ws.receive_json() == {
        "event_type": "start",
        "event": {"type": "video", "format": fmt},
    }
    return ws


@pytest.mark.parametrize(
    "color, expected",
    [("lime", (0, 255, 0)), ("red", (255, 0, 0))],
    ids=["changed", "static"],
)
async def test_mislabeled_h264_snapshot_skips_delayed_video_burst(
    comet, color, expected
):
    cached, delta = h264("red", "red")
    [current] = h264(color)

    async def media(request):
        ws = await start_video(request)
        await ws.send_bytes(cached)
        assert await ws.receive_bytes() == b"\x01"
        # An old keyframe can still be queued between the request and the ping.
        await asyncio.sleep(0.3)
        await ws.send_bytes(cached)
        await ws.send_bytes(delta)
        assert await ws.receive_bytes() == b"\x00"
        await ws.send_bytes(b"\xff")
        await ws.send_bytes(delta)  # Still waiting for the requested keyframe.
        await ws.send_bytes(current)
        return ws

    comet.frame = io.BytesIO(cached[2:])  # Served as image/jpeg.
    comet.stream = media
    [result] = await comet.mcp.call_tool(
        "screenshot", {"comet": "lab", "max_width": 320}
    )
    with Image.open(io.BytesIO(base64.b64decode(result.data))) as image:
        assert (image.format, image.size) == ("JPEG", (320, 160))
        assert image.getpixel((160, 80)) == pytest.approx(expected, abs=5)


@pytest.mark.parametrize("stall", [False, True], ids=["closed", "idle"])
async def test_lone_cached_frame_is_not_an_observation(comet, monkeypatch, stall):
    [cached] = h264("red")

    async def media(request):
        ws = await start_video(request)
        await ws.send_bytes(cached)
        assert await ws.receive_bytes() == b"\x01"
        assert await ws.receive_bytes() == b"\x00"
        await ws.send_bytes(b"\xff")
        if stall:
            await ws.receive()  # Stay open until the client times out.
        return ws

    monkeypatch.setattr(capture, "_VIDEO_IDLE_TIMEOUT", 0.2)
    comet.frame = io.BytesIO(cached[2:])
    comet.stream = media
    with pytest.raises(ToolError, match="may be cached"):
        await comet.mcp.call_tool("screenshot", {"comet": "lab"})
