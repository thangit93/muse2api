"""Generated images must be downloaded at full size, not as the on-screen preview.

muse.ai renders an image attachment as a ~498 px wide preview; ``currentSrc``
points at that variant. The driver collects every other URL the attachment
exposes (srcset, links, data-* attributes) and keeps the largest image that loads.
"""

from __future__ import annotations

import base64
import struct
from types import SimpleNamespace
from typing import Any

from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver, Tab
from muse2api.drivers.browser.imagesize import image_size

PREVIEW = "https://cdn.example/img.webp?stp=dst-webp_p498x885&oh=sig"
FULL = "https://cdn.example/img.webp?oh=sig"


def test_unresized_drops_resize_params_only():
    assert BrowserDriver._unresized(PREVIEW) == FULL
    assert BrowserDriver._unresized("https://cdn.example/a.png?width=500&token=x") == \
        "https://cdn.example/a.png?token=x"
    assert BrowserDriver._unresized("https://cdn.example/a.png?token=x") is None
    assert BrowserDriver._unresized("blob:https://muse.ai/123") is None


def test_candidates_put_full_size_first_and_preview_last():
    att = {"src": PREVIEW, "cands": ["https://cdn.example/big.png", PREVIEW]}
    assert BrowserDriver._image_candidates(att) == ["https://cdn.example/big.png", FULL, PREVIEW]


def test_candidates_without_extra_urls_is_just_src():
    assert BrowserDriver._image_candidates({"src": "blob:https://muse.ai/1"}) == ["blob:https://muse.ai/1"]


def test_candidates_capped_but_keep_preview():
    att = {"src": "blob:x", "cands": [f"https://cdn.example/{i}.png" for i in range(20)]}
    out = BrowserDriver._image_candidates(att)
    assert len(out) == BrowserDriver._MAX_IMAGE_CANDIDATES
    assert out[-1] == "blob:x"


class _Session:
    def __init__(self, result: dict[str, Any] | None, fallback: dict[str, Any]) -> None:
        self.result, self.fallback = result, fallback
        self.scripts: list[str] = []

    async def evaluate(self, script: str, **_: Any) -> dict[str, Any] | None:
        self.scripts.append(script)
        return self.result if "createImageBitmap" in script else self.fallback


def _driver() -> BrowserDriver:
    return BrowserDriver.__new__(BrowserDriver)


async def test_download_keeps_largest_image():
    big = base64.b64encode(b"BIG").decode()
    session = _Session({"ok": True, "url": FULL, "w": 1024, "h": 1820, "mime": "image/png", "b64": big},
                       {"ok": True, "b64": base64.b64encode(b"SMALL").decode()})
    tab = SimpleNamespace(session=session, net_images=[], net_before=set(), net_texts=[], net_frames=0)
    r = await _driver()._download(tab, {"src": PREVIEW, "cands": [PREVIEW]}, "image")  # type: ignore[arg-type]
    assert (r.data, r.width, r.height, r.mime) == (b"BIG", 1024, 1820, "image/png")
    assert len(session.scripts) == 1


async def test_download_falls_back_to_preview():
    session = _Session({"ok": False, "tried": [{"u": FULL, "err": "HTTP 403"}]},
                       {"ok": True, "mime": "image/webp", "b64": base64.b64encode(b"SMALL").decode()})
    tab = SimpleNamespace(session=session, net_images=[], net_before=set(), net_texts=[], net_frames=0)
    r = await _driver()._download(tab, {"src": PREVIEW, "cands": [PREVIEW], "w": 498, "h": 885},  # type: ignore[arg-type]
                                  "image")
    assert (r.data, r.width) == (b"SMALL", 498)
    assert len(session.scripts) == 2


def test_chat_state_collects_candidates():
    assert "imageCandidates(a, i)" in dom.CHAT_STATE
    assert "srcset" in dom.CHAT_STATE
    script = dom.fetch_largest_image([FULL, PREVIEW])
    assert FULL in script and "createImageBitmap" in script


def _png(w: int, h: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", w, h) + b"\x08\x02"


def test_image_size_formats():
    assert image_size(_png(1024, 1820)) == (1024, 1820)
    assert image_size(b"GIF89a" + struct.pack("<HH", 300, 200)) == (300, 200)
    jpeg = bytes.fromhex("ffd8ffe000104a46494600010200000100010000ffc0001108071c040003012200")
    assert image_size(jpeg) == (1024, 1820)
    vp8 = bytes.fromhex("524946468e6c00005745425056503820826c0000f0ee029d012af2017503")  # real muse.ai preview
    assert image_size(vp8) == (498, 885)
    vp8l = b"RIFF\0\0\0\0WEBPVP8L\0\0\0\0\x2f" + struct.pack("<I", 1023 | (1819 << 14))
    assert image_size(vp8l) == (1024, 1820)
    vp8x = b"RIFF\0\0\0\0WEBPVP8X\0\0\0\0\0\0\0\0" + (1023).to_bytes(3, "little") + (1819).to_bytes(3, "little")
    assert image_size(vp8x) == (1024, 1820)
    assert image_size(b"<html>") is None
    assert image_size(b"\x89PNG") is None


class _NetSession:
    """Answers Network.getResponseBody from ``bodies`` and DOM scripts with a failure."""

    def __init__(self, bodies: dict[str, bytes]) -> None:
        self.bodies = bodies
        self.listeners: dict[str, Any] = {}

    def on(self, method: str, cb: Any) -> None:
        self.listeners[method] = cb

    async def send(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        assert method == "Network.getResponseBody"
        return {"body": base64.b64encode(self.bodies[(params or {})["requestId"]]).decode(), "base64Encoded": True}

    async def evaluate(self, script: str, **_: Any) -> dict[str, Any]:
        return {"ok": False, "err": "dom"}


def _response(driver: BrowserDriver, tab: Tab, rid: str, url: str, mime: str = "image/webp") -> None:
    driver._on_response(tab, {"requestId": rid, "response": {"url": url, "mimeType": mime}})


async def test_download_takes_full_image_from_network():
    bodies = {"ref": _png(2048, 3640), "full": _png(1024, 1820), "wide": _png(2000, 1000),
              "small": _png(498, 885)}
    session = _NetSession(bodies)
    tab = Tab("acc", "ctx", "target", session)  # type: ignore[arg-type]
    driver = _driver()
    _response(driver, tab, "ref", "https://cdn.example/upload/ref.png")  # reference upload, before the prompt
    assert tab.net_images == [] and "https://cdn.example/upload/ref.png" in tab.net_before
    tab.net_recording = True
    _response(driver, tab, "ref2", "https://cdn.example/upload/ref.png")  # re-shown after send: still skipped
    _response(driver, tab, "full", "https://cdn.example/gen/full.png", "image/png")
    _response(driver, tab, "wide", "https://cdn.example/gen/banner.png", "image/png")  # other aspect ratio
    _response(driver, tab, "small", "https://cdn.example/gen/thumb.webp")
    _response(driver, tab, "x", "https://muse.ai/logo.svg", "image/svg+xml")
    _response(driver, tab, "y", "data:image/png;base64,xx", "image/png")
    assert [e["url"] for e in tab.net_images][-1] == "https://cdn.example/gen/thumb.webp"
    r = await driver._download(tab, {"src": "blob:x", "w": 498, "h": 885}, "image")
    assert (r.width, r.height, r.mime, r.data) == (1024, 1820, "image/png", bodies["full"])
    assert not tab.net_recording


async def test_network_image_ignored_when_not_larger():
    session = _NetSession({"small": _png(498, 885)})
    tab = Tab("acc", "ctx", "target", session, net_recording=True)  # type: ignore[arg-type]
    driver = _driver()
    _response(driver, tab, "small", "https://cdn.example/gen/thumb.png", "image/png")
    assert await driver._network_image(tab, 498, 885) == (None, [])


async def test_binary_fetch_is_measured_whatever_its_mime():
    session = _NetSession({"bin": _png(1024, 1820)})
    tab = Tab("acc", "ctx", "target", session, net_recording=True)  # type: ignore[arg-type]
    driver = _driver()
    driver._on_response(tab, {"requestId": "bin", "type": "Fetch",
                              "response": {"url": "https://api.muse.ai/file/abc", "mimeType": "application/octet-stream"}})
    driver._on_response(tab, {"requestId": "js", "type": "Script",
                              "response": {"url": "https://muse.ai/app.js", "mimeType": "text/javascript"}})
    best, _ = await driver._network_image(tab, 498, 885)
    assert best is not None and (best.width, best.mime) == (1024, "image/png")
    assert [e["id"] for e in tab.net_images] == ["bin"]


class _TextSession(_NetSession):
    async def send(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        return {"body": self.bodies[(params or {})["requestId"]].decode(), "base64Encoded": False}


async def test_json_and_websocket_payloads_give_candidates():
    full = base64.b64encode(_png(1024, 1820) + b"\0" * 200).decode()
    body = b'{"image":{"url":"https:\\/\\/cdn.muse.ai\\/gen\\/abc.webp?sig=1"},"thread":"https://muse.ai/thread/x"}'
    session = _TextSession({"json": body})
    tab = Tab("acc", "ctx", "target", session, net_recording=True)  # type: ignore[arg-type]
    driver = _driver()
    driver._on_response(tab, {"requestId": "json", "type": "Fetch",
                              "response": {"url": "https://muse.ai/api/run", "mimeType": "application/json"}})
    driver._on_ws_frame(tab, {"response": {"payloadData": '{"img":"data:image/png;base64,' + full + '"}'}})
    driver._on_ws_frame(tab, {"response": {"payloadData": "ping"}})
    best, urls = await driver._network_image(tab, 498, 885)
    assert urls == ["https://cdn.muse.ai/gen/abc.webp?sig=1"]
    assert best is not None and best.width == 1024 and tab.net_frames == 2
