"""The same bill under all four reader roles, as one image per bill for Teams (docs/screenshots/roles/).

    python scripts/screenshot_roles.py "H.R. 5511" "CA SB 1000" "SD SB 168"

For each role it opens Ask as that reader ("Viewing as"), asks "Tell me about <bill>" the way the
bill page's "Ask about it" link does, crops the answer's text, and puts the four side by side in a
2 x 2 grid with the role's name above each. Uses the installed Edge; the app must be running.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ROLES = [("aaa", "AAA staff"), ("arbitrator", "Arbitrator"), ("lawyer", "Lawyer"), ("aide", "Legal aid")]
PANEL_W = 900  # px per panel; two across is 1840 px with gutters, readable at Teams' preview size


def font(size: int, bold: bool = False):
    for name in (("segoeuib.ttf" if bold else "segoeui.ttf"), "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def grid(bill: str, shots: list[tuple[str, Path]], out: Path) -> None:
    panels = []
    for label, path in shots:
        im = Image.open(path).convert("RGB")
        im = im.resize((PANEL_W, int(im.height * PANEL_W / im.width)))
        head = Image.new("RGB", (PANEL_W, 56), "#ffffff")
        ImageDraw.Draw(head).text((4, 12), f"Viewing as: {label}", fill="#8a4b08", font=font(30, True))
        p = Image.new("RGB", (PANEL_W, head.height + im.height), "#ffffff")
        p.paste(head, (0, 0)); p.paste(im, (0, head.height))
        panels.append(p)
    gap, top = 40, 90
    rows = [panels[:2], panels[2:]]
    heights = [max(p.height for p in r) for r in rows]
    canvas = Image.new("RGB", (2 * PANEL_W + 3 * gap, top + sum(heights) + 3 * gap), "#f6f3ee")
    ImageDraw.Draw(canvas).text((gap, 26), f"{bill}: the same question under each reader role", fill="#1a1d29", font=font(38, True))
    y = top
    for r, h in zip(rows, heights):
        for i, p in enumerate(r):
            canvas.paste(p, (gap + i * (PANEL_W + gap), y))
        y += h + gap
    canvas.save(out, optimize=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bills", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:8001")
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "screenshots" / "roles")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    parts = args.out / "parts"
    parts.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for bill in args.bills:
            slug = re.sub(r"[^a-z0-9]+", "-", bill.lower()).strip("-")
            shots = []
            for role, label in ROLES:
                page = browser.new_page(viewport={"width": 1180, "height": 1400}, device_scale_factor=1.5)
                page.add_init_script("try { localStorage.setItem('nav.theme', JSON.stringify('light'));"
                                     f" localStorage.setItem('nav.profile', JSON.stringify({json.dumps(role)})); }} catch {{}}")
                page.goto(f"{args.url}/navigator?r={role}#/ask?q={quote('Tell me about ' + bill)}")
                page.wait_for_selector("article.answer .prose", timeout=300_000)
                page.wait_for_timeout(1500)
                path = parts / f"{slug}-{role}.png"
                page.locator("article.answer .prose").first.screenshot(path=str(path))
                shots.append((label, path))
                page.close()
            out = args.out / f"{slug}-four-roles.png"
            grid(bill, shots, out)
            print(out)
        browser.close()


if __name__ == "__main__":
    main()
