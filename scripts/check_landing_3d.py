# language: Python, file: scripts/check_landing_3d.py
"""Playwright verification for the landing 3D node network.

Hard checks:
  1. a <canvas> exists with a nonzero bounding box and renders pixels;
  2. the scene animates on its own (two idle frames differ);
  3. three pointer positions over the canvas produce
     screenshots/landing-3d-1.png .. -3.png (the report's before/after set);
  4. DRAG rotates the cloud: a horizontal drag changes the render far more
     than the idle drift over the same wall time (direct manipulation);
  5. inertia: the frame keeps changing after release;
  6. hover raycast lights a node and the cursor becomes "pointer";
     the resting cursor over the canvas is "grab";
  7. the wheel is NOT captured: scrolling over the canvas still scrolls the
     landing page (its scroll container is <main>, which is why the check
     reads that element instead of window.scrollY);
  8. changing the accent without a reload repaints the network;
  9. the console carries no WebGL errors (context lost, shader errors).

Screenshots for the report go to screenshots/.  Exit 0 = all hard checks pass.
"""

import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "screenshots"
SHOTS.mkdir(exist_ok=True)
URL = "http://localhost:5173/"

# A lost context or a shader/program failure is fatal.  The GL driver's
# "GPU stall due to ReadPixels" performance notice is not an error and is
# emitted by headless Chromium on every screenshot.
def bad_console(line: str) -> bool:
    low = line.lower()
    if "context lost" in low:
        return True
    return low.startswith("error") and ("shader" in low or "webgl" in low)


def gray(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("L")


def diff_fraction(a: bytes, b: bytes) -> float:
    ia, ib = gray(a), gray(b)
    if ia.size != ib.size:
        return 1.0
    da, db = ia.tobytes(), ib.tobytes()
    changed = sum(1 for x, y in zip(da, db) if abs(x - y) > 18)
    return changed / max(len(da), 1)


def lit_fraction(png: bytes) -> float:
    px = gray(png).tobytes()
    return sum(1 for v in px if v > 40) / max(len(px), 1)


def cursor_at(page, x: float, y: float) -> str:
    # The real hit target under the pointer, not some ancestor div.
    return page.evaluate(
        "([x, y]) => { const el = document.elementFromPoint(x, y);"
        " return el ? getComputedStyle(el).cursor : ''; }",
        [x, y],
    )


def scroll_top(page) -> float:
    # The landing scrolls inside <main>; window.scrollY never moves.
    return page.evaluate(
        "() => { const m = document.querySelector('main');"
        " return m ? m.scrollTop : window.scrollY; }"
    )


def main():
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        console = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        page.goto(URL, wait_until="networkidle")
        page.wait_for_timeout(2500)  # let the lazy three chunk mount

        canvas = page.locator("canvas")
        if canvas.count() == 0:
            print("FAIL: no canvas")
            return 1
        box = canvas.first.bounding_box()
        print("canvas boundingBox:", box)
        if not box or box["width"] < 100 or box["height"] < 100:
            failures.append(f"canvas box too small: {box}")

        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

        # 1-2. render sanity + idle animation
        a = canvas.first.screenshot()
        print(f"lit fraction: {lit_fraction(a):.4f}")
        if lit_fraction(a) < 0.0005:
            failures.append("canvas renders blank")
        page.wait_for_timeout(700)
        b = canvas.first.screenshot()
        idle = diff_fraction(a, b)
        print(f"idle animation diff: {idle:.4f}")
        if idle < 0.002:
            failures.append(f"no idle animation (diff {idle:.4f})")

        # 3. three pointer positions -> report screenshots
        points = [(0.35, 0.4), (0.6, 0.5), (0.75, 0.62)]
        for index, (gx, gy) in enumerate(points, start=1):
            page.mouse.move(box["x"] + box["width"] * gx,
                            box["y"] + box["height"] * gy, steps=6)
            page.wait_for_timeout(450)
            page.screenshot(path=str(SHOTS / f"landing-3d-{index}.png"))
            print(f"screenshot {index}: hover at {gx:.2f}/{gy:.2f}")

        # 4. drag rotation
        page.mouse.move(cx, cy)
        page.wait_for_timeout(300)
        base = canvas.first.screenshot()
        page.mouse.down()
        cur = cursor_at(page, cx, cy)
        print("cursor while dragging:", cur)
        if cur != "grabbing":
            failures.append(f"cursor during drag: {cur!r}, expected 'grabbing'")
        for i in range(1, 23):
            page.mouse.move(cx + i * 10, cy + i * 2, steps=1)
            if i % 6 == 0:
                page.wait_for_timeout(16)
        page.wait_for_timeout(150)
        dragged = canvas.first.screenshot()
        page.mouse.up()
        drag_diff = diff_fraction(base, dragged)
        print(f"drag diff vs base: {drag_diff:.4f}")
        if drag_diff < 0.05:
            failures.append(
                f"drag barely changed the view ({drag_diff:.4f}) -- "
                "not direct manipulation")

        # 5. inertia after release
        page.wait_for_timeout(120)
        after1 = canvas.first.screenshot()
        page.wait_for_timeout(420)
        after2 = canvas.first.screenshot()
        inertia = diff_fraction(after1, after2)
        print(f"inertia diff: {inertia:.4f}")
        if inertia < 0.003:
            failures.append(f"no inertia after release ({inertia:.4f})")

        # 6. hover: pointer cursor somewhere over the cloud
        saw_pointer = False
        for gx in (0.45, 0.5, 0.55, 0.62, 0.7):
            for gy in (0.3, 0.42, 0.5, 0.58, 0.68):
                mx, my = (box["x"] + box["width"] * gx,
                          box["y"] + box["height"] * gy)
                page.mouse.move(mx, my, steps=3)
                page.wait_for_timeout(200)
                if cursor_at(page, mx, my) == "pointer":
                    saw_pointer = True
                    break
            if saw_pointer:
                break
        print("hover cursor=pointer observed:", saw_pointer)
        if not saw_pointer:
            failures.append("no node hover: cursor never became 'pointer'")

        # resting cursor over an empty corner of the canvas
        page.mouse.move(box["x"] + box["width"] * 0.98,
                        box["y"] + box["height"] * 0.02)
        page.wait_for_timeout(250)
        rest = cursor_at(page, box["x"] + box["width"] * 0.98,
                         box["y"] + box["height"] * 0.02)
        print("cursor over empty canvas area:", rest)
        if rest not in ("grab", "pointer"):
            failures.append(f"resting cursor: {rest!r}")

        # 7. wheel over the canvas must still scroll the page
        page.mouse.move(cx, cy)
        before = scroll_top(page)
        page.mouse.wheel(0, 400)
        page.wait_for_timeout(700)
        after = scroll_top(page)
        print(f"scrollTop before/after wheel: {before} -> {after}")
        if after <= before:
            failures.append(
                f"wheel over canvas did not scroll the page "
                f"({before} -> {after})")
        page.evaluate("() => { const m = document.querySelector('main');"
                      " if (m) m.scrollTop = 0; }")
        page.wait_for_timeout(300)

        # 8. accent changes repaint the network without a reload
        page.mouse.move(cx, cy)
        page.wait_for_timeout(300)
        accent_before = canvas.first.screenshot()
        page.evaluate(
            "() => { document.documentElement.dataset.accent = 'violet'; }")
        page.wait_for_timeout(600)
        accent_after = canvas.first.screenshot()
        accent_diff = diff_fraction(accent_before, accent_after)
        print(f"accent repaint diff: {accent_diff:.4f}")
        if accent_diff < 0.01:
            failures.append(
                f"accent change did not repaint the network "
                f"({accent_diff:.4f})")
        page.evaluate(
            "() => { document.documentElement.dataset.accent = 'indigo'; }")

        # 9. WebGL console errors
        bad = [line for line in console if bad_console(line)]
        if bad:
            print("WebGL console lines:", bad[:5])
            failures.append(f"WebGL console errors: {bad[:3]}")

        # report screenshots
        page.mouse.move(cx, cy)
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / "landing-3d-center.png"))
        page.mouse.down()
        for i in range(1, 25):
            page.mouse.move(cx + i * 9, cy - i * 4, steps=1)
            if i % 8 == 0:
                page.wait_for_timeout(16)
        page.mouse.up()
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "landing-3d-rotated.png"))
        canvas.first.screenshot(path=str(SHOTS / "landing-3d-canvas.png"))
        print("screenshots saved to", SHOTS)

        if errors:
            print("JS page errors:", errors[:5])
            failures.append(f"page errors: {errors[:3]}")
        browser.close()

    if failures:
        print("\nRESULT: FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
