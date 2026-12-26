"""Decode a display image; no OCR or visual interpretation."""

import asyncio
import io
import json
from importlib import import_module

import aiohttp

from . import CometError

_VIDEO_IDLE_TIMEOUT = 5


def jpeg(image, max_width):
    if image.width > max_width:
        image = image.resize((max_width, round(image.height * max_width / image.width)))
    output = io.BytesIO()
    image.convert("RGB").save(output, format="JPEG", quality=85)
    return output.getvalue()


async def capture(http, url, max_width, *, start_stream):
    # On a cold install, loading native libraries can outlast MCP discovery
    # or delay a key release on another Comet. Load them off the event loop.
    image_module = await asyncio.to_thread(import_module, "PIL.Image")

    # Some Comet firmware returns H.264 bytes with an image/jpeg content type.
    # Inspect bytes, then use the same direct video endpoint as the web console.
    for delay in (0, 0.15, 0.3, 0.6, 1.2):
        await asyncio.sleep(delay)
        async with http.get(
            url + "/api/streamer/snapshot",
            params={"allow_offline": "true"},
        ) as response:
            if response.status == 503:
                if start_stream is not None:
                    await start_stream()
                    start_stream = None
                continue
            if response.status != 200:
                raise CometError(f"Screenshot returned HTTP {response.status}")
            data = await response.read()
            if data.startswith(b"\xff\xd8\xff"):
                with image_module.open(io.BytesIO(data)) as image:
                    return jpeg(image, max_width)
            break

    av = await asyncio.to_thread(import_module, "av")

    if start_stream is not None:
        await start_stream()

    saw_frame = False
    try:
        async with (
            asyncio.timeout(12),
            http.ws_connect(
                url + "/api/media/ws",
                max_msg_size=16 * 1024 * 1024,
                timeout=aiohttp.ClientWSTimeout(
                    ws_receive=_VIDEO_IDLE_TIMEOUT, ws_close=5
                ),
            ) as ws,
        ):
            fmt = await _start_video(ws)
            synced = False
            decoder = None
            async for message in ws:
                if message.type != aiohttp.WSMsgType.BINARY:
                    continue
                data = message.data
                if data == b"\xff" and saw_frame:
                    synced = True
                    continue
                if len(data) < 3 or data[0] != 1:
                    continue
                if not saw_frame:
                    # Request a keyframe before pinging. Skip the possibly cached
                    # first frame and everything sent before the ping reply.
                    saw_frame = True
                    if fmt != "jpeg":
                        await ws.send_bytes(b"\x01")
                    await ws.send_bytes(b"\x00")
                if not synced:
                    continue
                if decoder is None:
                    if fmt != "jpeg" and not data[1]:
                        continue
                    decoder = av.CodecContext.create(
                        {"h265": "hevc", "jpeg": "mjpeg"}.get(fmt, fmt), "r"
                    )
                frames = decoder.decode(av.Packet(data[2:]))
                if frames:
                    return jpeg(frames[-1].to_image(), max_width)
    except TimeoutError:
        if not saw_frame:
            raise
    if saw_frame:
        raise CometError(
            "The initial video frame may be cached. No fresh frame confirmed. "
            "Retry observation before sending input."
        )
    raise CometError("Comet video connection closed before a frame arrived")


async def _start_video(ws):
    async for message in ws:
        if message.type != aiohttp.WSMsgType.TEXT:
            continue
        event = json.loads(message.data)
        if event.get("event_type") != "media":
            continue
        formats = event["event"]["video"]
        fmt = next((f for f in ("h264", "h265", "jpeg") if f in formats), None)
        if fmt is None:
            raise CometError("No supported Comet video format")
        await ws.send_json(
            {"event_type": "start", "event": {"type": "video", "format": fmt}}
        )
        return fmt
    raise CometError("Comet video connection closed before a frame arrived")
