"""Screenshots of the screens UI (/navigator) for review, taken with the installed Edge (no browser download).

    python scripts/screenshot_screens.py --url http://127.0.0.1:8001 --out docs/screenshots/feedback-nov16 \
        --shot "bill-view=#/bill?id=us-ca/2025-2026/sb/53" --hover ".legend .info-btn"

Each --shot is name=hash-route. --hover (optional, same order as --shot, "-" for none) hovers a selector
before the shot so its tooltip shows. --ready waits for a selector; --clip crops to one.
In Git Bash set MSYS_NO_PATHCONV=1, or it rewrites "=#/route" arguments into Windows paths.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8001")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--shot", action="append", default=[], help="name=#/route")
    ap.add_argument("--hover", action="append", default=[], help="selector to hover, or -")
    ap.add_argument("--clip", action="append", default=[], help="selector to crop to, or - for the viewport")
    ap.add_argument("--ready", action="append", default=[], help="selector that must appear before the shot, or -")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--theme", choices=("light", "dark"), default="light")
    ap.add_argument("--wait", type=float, default=2.0, help="seconds to let animations finish")
    ap.add_argument("--timeout", type=float, default=240.0, help="seconds to wait for a slow screen (Ask)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": args.width, "height": args.height}, device_scale_factor=1.5)
        page.add_init_script(f"try {{ localStorage.setItem('nav.theme', JSON.stringify('{args.theme}')); }} catch {{}}")
        for i, spec in enumerate(args.shot):
            name, route = spec.split("=", 1)
            # a distinct query string forces a full page load: a hash-only change can leave the old screen up
            page.goto(f"{args.url}/navigator?shot={i}{route}")
            page.wait_for_load_state("networkidle", timeout=args.timeout * 1000)
            page.wait_for_function("!document.querySelector('#main .loading')", timeout=args.timeout * 1000)
            ready = args.ready[i] if i < len(args.ready) else "-"
            if ready != "-":
                page.wait_for_selector(ready, timeout=args.timeout * 1000)
            page.wait_for_timeout(args.wait * 1000)
            hover = args.hover[i] if i < len(args.hover) else "-"
            # the sticky top bar would cover a cropped element; let it scroll away for the shot
            page.add_style_tag(content=".top { position: static !important; }")
            if hover != "-":  # focus, not hover: a tooltip shown on focus stays open while the shot scrolls
                page.locator(hover).first.scroll_into_view_if_needed()
                page.locator(hover).first.focus()
                page.wait_for_timeout(400)
            clip = args.clip[i] if i < len(args.clip) else "-"
            path = args.out / f"{name}.png"
            if clip != "-":
                page.locator(clip).first.screenshot(path=str(path))
            else:
                page.screenshot(path=str(path))
            print(path)
        browser.close()


if __name__ == "__main__":
    main()
