import base64
import io
from fractions import Fraction
from itertools import count

import av
import pytest
from aiohttp import web
from PIL import Image

from comet_kvm import capture


@pytest.mark.anyio
async def test_mislabeled_h264_snapshot_uses_fresh_video_frame(comet, monkeypatch):
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = size = (640, 320)
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 30)
    encoder.options = {"tune": "zerolatency"}
    [stale] = encoder.encode(av.VideoFrame.from_image(Image.new("RGB", size, "red")))
    [fresh] = encoder.encode(av.VideoFrame.from_image(Image.new("RGB", size, "lime")))

    async def media(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"event_type": "media", "event": {"video": ["h264"]}})
        await ws.receive_bytes()  # Ping
        assert await ws.receive_json() == {
            "event_type": "start",
            "event": {"type": "video", "format": "h264"},
        }
        await ws.send_bytes(b"\x01\x01" + bytes(stale))
        await ws.send_bytes(b"\x01\x00" + bytes(fresh))
        return ws

    # Advance past the keyframe freshness window without sleeping.
    monkeypatch.setattr(capture, "monotonic", count(10, 0.125).__next__)
    comet.frame = io.BytesIO(bytes(stale))  # Served as image/jpeg.
    comet.stream = media
    [result] = await comet.mcp.call_tool(
        "screenshot", {"comet": "lab", "max_width": 320}
    )

    with Image.open(io.BytesIO(base64.b64decode(result.data))) as image:
        assert (image.format, image.size) == ("JPEG", (320, 160))
        assert image.getpixel((160, 80)) == pytest.approx((0, 255, 0), abs=5)
