"""Generated images must be downloaded at full size, not as the on-screen preview.

muse.ai renders an image attachment as a ~498 px wide preview; ``currentSrc``
points at that variant. The driver collects every other URL the attachment
exposes (srcset, links, data-* attributes) and keeps the largest image that loads.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any

from muse2api.drivers.browser import dom
from muse2api.drivers.browser.driver import BrowserDriver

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
    tab = SimpleNamespace(session=session)
    r = await _driver()._download(tab, {"src": PREVIEW, "cands": [PREVIEW]}, "image")  # type: ignore[arg-type]
    assert (r.data, r.width, r.height, r.mime) == (b"BIG", 1024, 1820, "image/png")
    assert len(session.scripts) == 1


async def test_download_falls_back_to_preview():
    session = _Session({"ok": False, "tried": [{"u": FULL, "err": "HTTP 403"}]},
                       {"ok": True, "mime": "image/webp", "b64": base64.b64encode(b"SMALL").decode()})
    tab = SimpleNamespace(session=session)
    r = await _driver()._download(tab, {"src": PREVIEW, "cands": [PREVIEW], "w": 498, "h": 885},  # type: ignore[arg-type]
                                  "image")
    assert (r.data, r.width) == (b"SMALL", 498)
    assert len(session.scripts) == 2


def test_chat_state_collects_candidates():
    assert "imageCandidates(a, i)" in dom.CHAT_STATE
    assert "srcset" in dom.CHAT_STATE
    script = dom.fetch_largest_image([FULL, PREVIEW])
    assert FULL in script and "createImageBitmap" in script
