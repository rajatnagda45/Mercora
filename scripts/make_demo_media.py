"""Generate README screenshots and demo GIF from the running app.

Usage (macOS / Linux):
    # 1. Start the app
    docker compose up -d

    # 2. Run with mocked data (no live Groq calls)
    python scripts/make_demo_media.py --base-url http://localhost:8000 --out docs/media/

    # 3. Or point at the live site
    python scripts/make_demo_media.py --base-url https://multi-agent-chatbot-58ur.onrender.com --out docs/media/

Requirements:
    playwright (already in requirements.txt): pip install playwright && playwright install chromium
    ffmpeg (system): brew install ffmpeg  or  apt install ffmpeg
    gifski (optional, better GIF quality): brew install gifski

Output files in --out/:
    screenshot-welcome.png   — initial welcome screen
    screenshot-search.png    — product search results with cards
    screenshot-orders.png    — order list cards
    screenshot-cancel.png    — cancel confirmation (Yes/No buttons)
    screenshot-mobile.png    — 375px mobile view with sidebar open
    screenshot-dark.png      — dark mode
    demo.gif                 — animated walkthrough (~60 frames at 2 fps)
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright, Route
except ImportError:
    sys.exit("Install playwright first: pip install playwright && playwright install chromium")

# ── Mock data ──────────────────────────────────────────────────────────────────

DEMO_PRODUCTS = [
    {
        "product_id": "P001",
        "title": "Havells Heataire 2000W Fan Heater",
        "brand": "Havells",
        "price": 1899,
        "rating": 4.3,
        "image": "https://m.media-amazon.com/images/I/51SfHqH%2BCEL.jpg",
        "link": "https://www.amazon.in/dp/B07R4V7KGH",
    },
    {
        "product_id": "P002",
        "title": "Orpat OEH-1220 2000W Room Heater",
        "brand": "Orpat",
        "price": 1549,
        "rating": 4.1,
        "image": "https://m.media-amazon.com/images/I/41JsAlhNmkL.jpg",
        "link": "https://www.amazon.in/dp/B00J39IXZM",
    },
    {
        "product_id": "P003",
        "title": "Bajaj Majesty RX11 1000W Room Heater",
        "brand": "Bajaj",
        "price": 1249,
        "rating": 4.0,
        "image": "https://m.media-amazon.com/images/I/41K1X8X9YoL.jpg",
        "link": "https://www.amazon.in/dp/B00FMGQBP0",
    },
]

DEMO_ORDERS = [
    {"order_id": "ORD-2001", "product_name": "Sony Bravia 43\" TV", "status": "delivered"},
    {"order_id": "ORD-2002", "product_name": "Havells Steam Iron", "status": "shipped"},
    {"order_id": "ORD-2003", "product_name": "Boat Airdopes 141 TWS", "status": "processing"},
]

CHAT_SESSION = "demo-session-001"


def _reply(text, session_id=CHAT_SESSION, **kwargs):
    return json.dumps({"response": text, "session_id": session_id, **kwargs})


def _mock_chat(route: Route, body_json: str):
    route.fulfill(status=200, content_type="application/json", body=body_json)


def _stub_chat(page, reply_json: str):
    import re

    page.route(
        re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
        lambda route: _mock_chat(route, reply_json),
    )


def _unstub(page):
    import re

    page.unroute(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"))


# ── Capture helpers ───────────────────────────────────────────────────────────


def _goto(page, url, wait_for=".message.assistant"):
    import re

    page.route(re.compile(r"/messages/.*"), lambda r: r.fulfill(status=404))
    page.goto(url)
    page.evaluate("localStorage.removeItem('chat_session_id')")
    if wait_for:
        page.wait_for_selector(wait_for, timeout=15_000)


def screenshot(page, path: Path, label: str):
    page.screenshot(path=str(path), full_page=False)
    print(f"  ✓ {label} → {path.name}")


# ── Scenes ────────────────────────────────────────────────────────────────────


def scene_welcome(page, url: str, out: Path):
    _goto(page, f"{url}/static/chat.html")
    page.wait_for_timeout(500)
    screenshot(page, out / "screenshot-welcome.png", "Welcome screen")


def scene_search(page, url: str, out: Path):
    _stub_chat(
        page,
        _reply(
            "Here are some room heaters under ₹2,000:",
            products=DEMO_PRODUCTS,
            active_filters=[
                {"field": "product", "label": "room heater", "removable": False},
                {"field": "max_price", "label": "under ₹2,000", "removable": True},
            ],
        ),
    )
    _goto(page, f"{url}/static/chat.html")
    page.locator("#messageInput").fill("something to keep my room warm under 2000")
    page.locator("#sendButton").click()
    page.wait_for_selector(".product-card", timeout=10_000)
    page.wait_for_timeout(400)
    screenshot(page, out / "screenshot-search.png", "Product search")
    _unstub(page)


def scene_orders(page, url: str, out: Path):
    _stub_chat(page, _reply("Here are your recent orders:", orders=DEMO_ORDERS))
    _goto(page, f"{url}/static/chat.html")
    page.locator("#messageInput").fill("my orders")
    page.locator("#sendButton").click()
    page.wait_for_selector(".order-card", timeout=10_000)
    page.wait_for_timeout(300)
    screenshot(page, out / "screenshot-orders.png", "Orders list")
    _unstub(page)


def scene_cancel(page, url: str, out: Path):
    _stub_chat(
        page,
        _reply(
            "Are you sure you want to cancel **ORD-2002** (Havells Steam Iron)?",
            action={"type": "confirm_cancel"},
        ),
    )
    _goto(page, f"{url}/static/chat.html")
    page.locator("#messageInput").fill("cancel my steam iron order")
    page.locator("#sendButton").click()
    page.wait_for_selector(".btn-confirm-yes", timeout=10_000)
    page.wait_for_timeout(300)
    screenshot(page, out / "screenshot-cancel.png", "Cancel confirmation")
    _unstub(page)


def scene_mobile(page, url: str, out: Path):
    page.set_viewport_size({"width": 375, "height": 812})
    _goto(page, f"{url}/static/chat.html")
    page.wait_for_timeout(200)
    page.locator("#sidebarToggle").click()
    page.wait_for_timeout(300)
    screenshot(page, out / "screenshot-mobile.png", "Mobile sidebar")
    page.set_viewport_size({"width": 1280, "height": 800})


def scene_dark(page, url: str, out: Path):
    _goto(page, f"{url}/static/chat.html")
    page.evaluate("localStorage.setItem('mercora-theme', 'dark'); " "document.documentElement.dataset.theme = 'dark';")
    page.wait_for_timeout(300)
    screenshot(page, out / "screenshot-dark.png", "Dark mode")
    page.evaluate("localStorage.removeItem('mercora-theme'); " "document.documentElement.dataset.theme = 'light';")


# ── GIF assembly ──────────────────────────────────────────────────────────────


def make_gif(frame_dir: Path, out_path: Path):
    frames = sorted(frame_dir.glob("frame-*.png"))
    if not frames:
        print("  ⚠ No frames to assemble into GIF.")
        return

    # Try gifski first (better quality), fall back to ffmpeg
    gifski = subprocess.run(["which", "gifski"], capture_output=True).returncode == 0
    if gifski:
        cmd = [
            "gifski",
            "--fps",
            "2",
            "--width",
            "1280",
            "--output",
            str(out_path),
            *[str(f) for f in frames],
        ]
    else:
        # ffmpeg palette-based approach
        palette = frame_dir / "palette.png"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-framerate",
                "2",
                "-pattern_type",
                "glob",
                "-i",
                str(frame_dir / "frame-*.png"),
                "-vf",
                "palettegen",
                str(palette),
            ],
            check=True,
            capture_output=True,
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-framerate",
            "2",
            "-pattern_type",
            "glob",
            "-i",
            str(frame_dir / "frame-*.png"),
            "-i",
            str(palette),
            "-filter_complex",
            "paletteuse",
            "-loop",
            "0",
            str(out_path),
        ]

    result = subprocess.run(cmd, capture_output=True)
    if result.returncode == 0:
        print(f"  ✓ GIF → {out_path.name}")
    else:
        print(f"  ⚠ GIF assembly failed: {result.stderr.decode()[:200]}")


def capture_gif_frames(page, url: str, frame_dir: Path):
    """Capture a sequence of frames for the animated walkthrough."""
    idx = 0

    def frame(label=""):
        nonlocal idx
        path = frame_dir / f"frame-{idx:04d}.png"
        page.screenshot(path=str(path))
        idx += 1
        if label:
            print(f"    frame {idx}: {label}")

    # Welcome
    _goto(page, f"{url}/static/chat.html")
    page.wait_for_timeout(600)
    for _ in range(4):
        frame("welcome")

    # Type search query
    page.locator("#messageInput").click()
    for char in "something to keep my room warm under 2000":
        page.keyboard.type(char, delay=0)
    for _ in range(3):
        frame("typing query")

    # Submit and show results
    _stub_chat(
        page,
        _reply(
            "Here are some room heaters under ₹2,000:",
            products=DEMO_PRODUCTS,
            active_filters=[{"field": "product", "label": "room heater", "removable": False}],
        ),
    )
    page.locator("#sendButton").click()
    page.wait_for_selector(".product-card", timeout=10_000)
    page.wait_for_timeout(400)
    for _ in range(6):
        frame("search results")
    _unstub(page)

    # Follow-up question
    page.locator("#messageInput").fill("which of these is the most powerful?")
    for _ in range(2):
        frame("follow-up typed")
    _stub_chat(page, _reply("The **Havells Heataire** at 2000W is the most powerful option."))
    page.locator("#sendButton").click()
    page.wait_for_function("document.querySelectorAll('.message.assistant').length >= 3", timeout=8000)
    page.wait_for_timeout(400)
    for _ in range(5):
        frame("qa reply")
    _unstub(page)

    # Orders
    _stub_chat(page, _reply("Here are your recent orders:", orders=DEMO_ORDERS))
    page.locator("#messageInput").fill("where is my TV order?")
    page.locator("#sendButton").click()
    page.wait_for_selector(".order-card", timeout=8000)
    page.wait_for_timeout(300)
    for _ in range(5):
        frame("orders")
    _unstub(page)

    # Cancel
    _stub_chat(page, _reply("Cancel **ORD-2002**?", action={"type": "confirm_cancel"}))
    page.locator("#messageInput").fill("cancel my steam iron order")
    page.locator("#sendButton").click()
    page.wait_for_selector(".btn-confirm-yes", timeout=8000)
    for _ in range(4):
        frame("cancel confirm")
    _unstub(page)


# ── Main ──────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8000", help="App base URL")
    parser.add_argument("--out", default="docs/media", help="Output directory")
    parser.add_argument("--gif-only", action="store_true", help="Skip screenshots, only build GIF")
    parser.add_argument("--no-gif", action="store_true", help="Skip GIF assembly")
    parser.add_argument("--headless", action="store_true", default=True, help="Headless browser (default)")
    parser.add_argument("--headed", dest="headless", action="store_false", help="Show browser window")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=args.headless)
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            color_scheme="light",
        )
        page = ctx.new_page()

        print(f"\nCapturing from {args.base_url} → {out}/\n")

        if not args.gif_only:
            print("Screenshots:")
            scene_welcome(page, args.base_url, out)
            scene_search(page, args.base_url, out)
            scene_orders(page, args.base_url, out)
            scene_cancel(page, args.base_url, out)
            scene_mobile(page, args.base_url, out)
            scene_dark(page, args.base_url, out)

        if not args.no_gif:
            print("\nGIF frames:")
            with tempfile.TemporaryDirectory() as tmp:
                frame_dir = Path(tmp)
                capture_gif_frames(page, args.base_url, frame_dir)
                make_gif(frame_dir, out / "demo.gif")

        ctx.close()
        browser.close()

    print(f"\nDone. Files in {out}/")


if __name__ == "__main__":
    main()
