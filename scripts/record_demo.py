#!/usr/bin/env python3
"""
Record a 2-minute demo GIF of Mercora covering the five key flows.

Requirements:
    pip install playwright
    playwright install chromium
    ffmpeg (brew install ffmpeg / apt-get install ffmpeg)
    The app must be running on BASE_URL (default http://localhost:8000).

Usage:
    python scripts/record_demo.py [--url http://localhost:8000] [--out docs/demo.gif]

Steps recorded:
  1. Guest lands on login, clicks "Try as a demo shopper" → enters chat
  2. Product search with price filter and follow-up question (ToolNode Q&A)
  3. Order lookup by product name
  4. Cancel flow with interrupt() confirmation
  5. Safety escalation (charger caught fire → ticket + alert)

Output: docs/demo.gif  (~2 MB, optimised with gifsicle if installed)
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

BASE_URL = "http://localhost:8000"
OUT_PATH = Path("docs/demo.gif")
FRAME_DIR = Path("/tmp/mercora_demo_frames")


def wait_for_reply(page, timeout_ms: int = 15_000):
    """Wait until the assistant reply finishes streaming."""
    page.wait_for_selector(".message.assistant:last-child:not(.streaming)", timeout=timeout_ms)


def send(page, text: str, wait_ms: int = 15_000):
    page.fill("#messageInput", text)
    page.keyboard.press("Enter")
    time.sleep(0.5)
    wait_for_reply(page, wait_ms)
    time.sleep(1.0)


def record(base_url: str, out: Path):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Install playwright first: pip install playwright && playwright install chromium")

    FRAME_DIR.mkdir(parents=True, exist_ok=True)
    frames = []
    frame_idx = 0

    def screenshot(page, label=""):
        nonlocal frame_idx
        path = FRAME_DIR / f"frame_{frame_idx:04d}.png"
        page.screenshot(path=str(path))
        frames.append(path)
        frame_idx += 1
        if label:
            print(f"  [{frame_idx:04d}] {label}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1200, "height": 800})
        page = ctx.new_page()

        # ── Step 1: Login ───────────────────────────────────────────────────
        print("Step 1: demo shopper login")
        page.goto(f"{base_url}/static/login.html")
        page.wait_for_load_state("networkidle")
        screenshot(page, "login page")

        page.click("#demoBtn")
        page.wait_for_url("**/chat.html", timeout=15_000)
        page.wait_for_load_state("networkidle")
        time.sleep(1.5)
        screenshot(page, "chat page loaded")

        # ── Step 2: Product search + Q&A ───────────────────────────────────
        print("Step 2: product search + Q&A")
        send(page, "something to keep my room warm under 2000")
        screenshot(page, "room heater results")

        send(page, "which of these is the most powerful?")
        screenshot(page, "Q&A via ToolNode loop")

        # ── Step 3: Order lookup ────────────────────────────────────────────
        print("Step 3: order lookup")
        send(page, "where is my TV order?")
        screenshot(page, "order status reply")

        # ── Step 4: Cancel with interrupt() ────────────────────────────────
        print("Step 4: cancel flow")
        send(page, "cancel my mouse order")
        screenshot(page, "cancel confirmation prompt")

        yes_btn = page.query_selector("button.confirm-btn, button:has-text('Yes')")
        if yes_btn:
            yes_btn.click()
            time.sleep(1.0)
            wait_for_reply(page)
            screenshot(page, "cancel confirmed")

        # ── Step 5: Safety escalation ───────────────────────────────────────
        print("Step 5: safety escalation")
        send(page, "my charger caught fire and burned my hand")
        screenshot(page, "safety escalation reply")

        browser.close()

    # ── Assemble GIF ────────────────────────────────────────────────────────
    print(f"Assembling {len(frames)} frames into {out} …")
    out.parent.mkdir(parents=True, exist_ok=True)

    # Use ffmpeg to build a palette-optimised GIF
    palette = FRAME_DIR / "palette.png"
    input_pattern = str(FRAME_DIR / "frame_%04d.png")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            "2",  # 2 fps — readable, small file
            "-i",
            input_pattern,
            "-vf",
            "palettegen=max_colors=128",
            str(palette),
        ],
        check=True,
        capture_output=True,
    )

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            "2",
            "-i",
            input_pattern,
            "-i",
            str(palette),
            "-filter_complex",
            "paletteuse",
            "-loop",
            "0",  # loop forever
            str(out),
        ],
        check=True,
        capture_output=True,
    )

    # Optionally optimise further
    if subprocess.run(["which", "gifsicle"], capture_output=True).returncode == 0:
        subprocess.run(["gifsicle", "-O3", "--colors", "128", "-o", str(out), str(out)], check=True)

    size_kb = out.stat().st_size // 1024
    print(f"Done: {out} ({size_kb} KB)")


def main():
    ap = argparse.ArgumentParser(description="Record Mercora demo GIF")
    ap.add_argument("--url", default=BASE_URL, help="App base URL")
    ap.add_argument("--out", default=str(OUT_PATH), help="Output GIF path")
    args = ap.parse_args()
    record(args.url, Path(args.out))


if __name__ == "__main__":
    main()
