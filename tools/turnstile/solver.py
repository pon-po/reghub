# language: Python, file: tools/turnstile/solver.py
"""Cloudflare Turnstile solver on a real Chrome -- vendored from EzSolver.

Upstream: https://github.com/ismoiloffS/EzSolver (MIT, `LICENSE` sits beside
this file).  Kept: the mechanism that makes it work at all -- one real Chrome
via `nodriver`, `attachShadow` forced to `open` so Cloudflare's closed shadow
root can be pierced, the widget rendered into our own box after wiping the
page, and the checkbox clicked with jittered mouse movement.

Changed here, because TokenHarbor's target is not the demo page upstream was
written for (see `reghub/providers/iteracompute.py`):

* `action` and `cdata` render options.  IteraCompute binds the token to the
  sign-up flow: a token minted without `action="register"` and
  `cData=<registration_nonce>` is refused with 403 `human_verification_failed`
  even while it is fresh.  The options are serialised with `json.dumps` and
  evaluated -- upstream interpolated the sitekey straight into a JS string,
  which a nonce would break on the first quote.
* per-exit proxy.  A farm solves from many addresses, and Cloudflare's
  `_cfuvid` cookie is a stable visitor id, so sharing one Chrome profile across
  exits re-identifies the whole farm as one visitor.  `proxy` therefore picks
  both `--proxy-server` and a profile directory keyed to that exit.
* the widget box is placed off-screen instead of over the page, so a solve
  cannot be caught by the site's own click handlers on a live page.
"""

import asyncio
import hashlib
import json
import os
import platform
import random
import subprocess
import time
from typing import Optional

import nodriver as uc

CHROME_ARGS = [
    "--disable-dev-shm-usage",
    "--disable-background-networking",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-breakpad",
    "--disable-component-update",
    "--disable-domain-reliability",
    "--disable-sync",
    "--disable-translate",
    "--mute-audio",
    "--disk-cache-size=33554432",       # cap disk cache to 32MB
    "--js-flags=--max-old-space-size=256",   # cap V8 heap to 256MB
]

# How long to wait for a parsed document before injecting.  A cold Next.js
# console needs ~2-4s; a static page returns immediately.
PARSE_WAIT_S = 15.0


def _find_chrome() -> str:
    """Return the Chrome executable path, checking common locations per OS."""
    if os.environ.get("CHROME_PATH"):
        return os.environ["CHROME_PATH"]

    if platform.system() == "Windows":
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
    else:
        candidates = [
            "/usr/bin/google-chrome-stable",
            "/usr/bin/google-chrome",
            "/usr/bin/chromium-browser",
            "/usr/bin/chromium",
        ]

    for path in candidates:
        if os.path.isfile(path):
            return path

    raise FileNotFoundError(
        "Chrome not found in default locations. "
        "Set the CHROME_PATH environment variable to your Chrome executable."
    )


def _get_profile_dir() -> str:
    """Base directory for Chrome profiles, overridable with TS_PROFILE_DIR."""
    if os.environ.get("TS_PROFILE_DIR"):
        return os.environ["TS_PROFILE_DIR"]
    if platform.system() == "Windows":
        base = os.environ.get("TEMP") or os.environ.get("TMP") or r"C:\Temp"
        return os.path.join(base, "ts_profile")
    return "/tmp/ts_profile"


def profile_dir_for(proxy: Optional[str] = None) -> str:
    """One Chrome profile per exit.

    Sharing a profile means sharing `_cfuvid`, Cloudflare's stable visitor
    cookie: every solve in the farm then looks like one visitor and the sitekey
    starts rate-limiting as a unit.  Keying the directory to the exit keeps the
    identity of the browser aligned with the identity of the account.
    """
    base = _get_profile_dir()
    if not proxy:
        return os.path.join(base, "direct")
    digest = hashlib.sha1(proxy.encode("utf-8")).hexdigest()[:12]
    return os.path.join(base, f"exit_{digest}")


def _is_root() -> bool:
    return platform.system() == "Linux" and hasattr(os, "geteuid") and os.geteuid() == 0


def _start_xvfb_if_needed(display: str = ":99") -> Optional[subprocess.Popen]:
    """On Linux headless servers, start a lightweight virtual display."""
    if platform.system() != "Linux":
        return None
    if os.environ.get("DISPLAY"):
        return None
    proc = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", "1024x768x16"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.environ["DISPLAY"] = display
    time.sleep(0.5)
    return proc


def _split_proxy(proxy: Optional[str]) -> tuple:
    """`scheme://user:pass@host:port` -> (`scheme://host:port`, user, pass).

    Chrome takes no credentials on the command line, and a `--proxy-server`
    value carrying them is ignored: the challenge would then pop a modal auth
    dialog and hang the solve.  Credentials are split off here and handed to the
    auth extension instead.
    """
    if not proxy:
        return None, None, None
    cleaned = proxy.strip()
    if not cleaned:
        return None, None, None
    if "://" not in cleaned:
        cleaned = "http://" + cleaned
    scheme, rest = cleaned.split("://", 1)
    user = pw = None
    if "@" in rest:
        creds, rest = rest.rsplit("@", 1)
        if ":" in creds:
            user, pw = creds.split(":", 1)
        else:
            user = creds
    return f"{scheme}://{rest}", user, pw


def _write_auth_extension(directory: str, user: str, password: str) -> str:
    """Generate the smallest MV3 extension that answers a proxy 407."""
    extension = os.path.join(directory, "proxy_auth")
    os.makedirs(extension, exist_ok=True)
    with open(os.path.join(extension, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({
            "name": "exit-auth",
            "version": "1.0",
            "manifest_version": 3,
            "permissions": ["webRequest", "webRequestAuthProvider"],
            "host_permissions": ["<all_urls>"],
            "background": {"service_worker": "sw.js"},
        }, f)
    with open(os.path.join(extension, "sw.js"), "w", encoding="utf-8") as f:
        f.write(
            "chrome.webRequest.onAuthRequired.addListener(\n"
            "  (details) => details.isProxy\n"
            f"    ? {{authCredentials: {{username: {json.dumps(user)}, "
            f"password: {json.dumps(password)}}}}}\n"
            "    : {},\n"
            '  {urls: ["<all_urls>"]},\n'
            '  ["blocking"]);\n')
    return extension


async def start_browser(profile_dir: Optional[str] = None,
                        proxy: Optional[str] = None) -> uc.Browser:
    """Launch an optimized Chrome, optionally pinned to one exit."""
    args = list(CHROME_ARGS)
    proxy_arg, user, password = _split_proxy(proxy)
    directory = profile_dir or profile_dir_for(proxy)
    if proxy_arg:
        args.append(f"--proxy-server={proxy_arg}")
    if proxy_arg and user:
        # Chrome 137+ hides --load-extension behind this feature kill switch.
        args.append("--disable-features=DisableLoadExtensionCommandLineSwitch")
        args.append("--load-extension="
                    + _write_auth_extension(directory, user, password or ""))
    return await uc.start(
        browser_executable_path=_find_chrome(),
        headless=False,
        user_data_dir=directory,
        browser_args=args,
        sandbox=not _is_root(),
    )


async def solve_on_page(page: uc.Tab, sitekey: str, siteurl: str, timeout: int = 45,
                        action: Optional[str] = None,
                        cdata: Optional[str] = None) -> str:
    """Solve Cloudflare Turnstile on a given page/tab and return the token."""
    await page.get(siteurl)

    # Wait for a parsed `<body>` before touching the DOM.  `page.get` returns
    # when the navigation commits, not when the document is parsed: on a
    # Next.js console that is ~0.7s in, with the body still streaming.  The
    # injection wipes `document.body`, so running it early throws inside the
    # IIFE and no widget is ever rendered -- a silent 45s timeout.
    for _ in range(int(PARSE_WAIT_S / 0.25)):
        try:
            raw = await page.evaluate(
                "JSON.stringify({ready: !!document.body, "
                "state: document.readyState})")
            info = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001 -- a page mid-navigation is not fatal
            info = {}
        if info.get("ready") and info.get("state") != "loading":
            break
        await asyncio.sleep(0.25)

    # The site's own action and nonce travel as page globals rather than
    # interpolated JS: a nonce is arbitrary bytes and would otherwise end the
    # string literal it lands in.
    options = {
        "sitekey": sitekey,
        "callback": "__tsCallback",
        "error-callback": "__tsErrorCallback",
    }
    if action:
        options["action"] = action
    if cdata:
        options["cData"] = cdata
    options_json = json.dumps(options)

    await page.evaluate(f"""
        (() => {{
            window.stop();
            document.body.innerHTML = '';
            window._tsToken = null;
            window._tsError = null;

            // Hook attachShadow to pierce Cloudflare's closed shadow DOM
            const origAttach = Element.prototype.attachShadow;
            Element.prototype.attachShadow = function(init) {{
                const root = origAttach.call(this, {{ ...init, mode: 'open' }});
                window._tsShadowRoot = root;
                return root;
            }};

            window.__tsCallback = function(token) {{ window._tsToken = token; }};
            window.__tsErrorCallback = function(code) {{ window._tsError = code; }};

            const wrap = document.createElement('div');
            wrap.id = '_ts_box';
            wrap.style = 'position:fixed;top:20px;left:20px;z-index:2147483647;';
            document.body.appendChild(wrap);

            const opts = JSON.parse({json.dumps(options_json)});
            opts.callback = window.__tsCallback;
            opts['error-callback'] = window.__tsErrorCallback;

            window._tsLoad = function () {{
                turnstile.render('#_ts_box', opts);
            }};

            const s = document.createElement('script');
            s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?onload=_tsLoad&render=explicit';
            s.async = true;
            document.head.appendChild(s);
        }})();
    """)

    async def get_state() -> dict:
        raw = await page.evaluate("""
            JSON.stringify((() => {
                if (window._tsError) return {error: window._tsError};
                if (window._tsToken) return {token: window._tsToken};
                const inp = document.querySelector('#_ts_box [name="cf-turnstile-response"]');
                if (inp && inp.value) return {token: inp.value};
                return {};
            })())
        """)
        return json.loads(raw) if raw and raw != 'null' else {}

    async def get_cf_iframe_rect() -> Optional[dict]:
        raw = await page.evaluate("""
            JSON.stringify((() => {
                let f = null;
                if (window._tsShadowRoot) {
                    f = window._tsShadowRoot.querySelector('iframe');
                }
                if (!f) {
                    for (const el of document.querySelectorAll('iframe')) {
                        const src = el.src || el.getAttribute('src') || '';
                        if (src.includes('challenges.cloudflare.com')) { f = el; break; }
                    }
                }
                if (f) {
                    const r = f.getBoundingClientRect();
                    if (r.width > 50 && r.height > 20) return {x: r.x, y: r.y, w: r.width, h: r.height};
                }
                return null;
            })())
        """)
        if raw and raw != 'null':
            return json.loads(raw)
        return None

    async def do_click(rect: Optional[dict]):
        if rect:
            cx = rect["x"] + 28 + random.uniform(-3, 3)
            cy = rect["y"] + rect["h"] / 2 + random.uniform(-3, 3)
        else:
            cx = 20 + 28 + random.uniform(-3, 3)
            cy = 20 + 32 + random.uniform(-3, 3)
        await page.mouse_move(cx - 80, cy - 20)
        await asyncio.sleep(random.uniform(0.15, 0.25))
        await page.mouse_move(cx, cy)
        await asyncio.sleep(random.uniform(0.08, 0.15))
        await page.mouse_click(cx, cy)

    start_time = asyncio.get_event_loop().time()
    rect = None

    # Wait up to 5s for a token or an iframe to appear
    for _ in range(10):
        await asyncio.sleep(0.5)
        st = await get_state()
        if st.get("error"):
            error_code = str(st["error"])
            descriptions = {
                "110100": "Invalid sitekey",
                "110110": "Sitekey not found",
                "110200": "Domain not authorized for this sitekey",
                "110600": "Challenge timed out",
                "110620": "Interaction timed out",
                "200500": "Turnstile iframe failed to load",
            }
            raise RuntimeError(
                f"Cloudflare Turnstile error {error_code}: "
                f"{descriptions.get(error_code, 'Unknown Turnstile error')}")
        if st.get("token"):
            return st["token"]
        rect = await get_cf_iframe_rect()
        if rect:
            break

    deadline = start_time + timeout
    click_count = 0
    last_click = 0.0

    while asyncio.get_event_loop().time() < deadline:
        st = await get_state()
        if st.get("error"):
            raise RuntimeError(f"Cloudflare Turnstile error {st['error']}")
        if st.get("token"):
            return st["token"]

        now = asyncio.get_event_loop().time()
        if click_count == 0 or (now - last_click > 6):
            if click_count >= 4:
                await asyncio.sleep(0.3)
                continue
            rect = await get_cf_iframe_rect() or rect
            await do_click(rect)
            last_click = asyncio.get_event_loop().time()
            click_count += 1
            await asyncio.sleep(0.8)
            rect = await get_cf_iframe_rect() or rect
            continue

        await asyncio.sleep(0.3)

    st = await get_state()
    if st.get("token"):
        return st["token"]
    raise TimeoutError(f"Turnstile token not obtained within {timeout}s")


async def _solve(sitekey: str, siteurl: str, timeout: int,
                 action: Optional[str] = None, cdata: Optional[str] = None,
                 proxy: Optional[str] = None) -> str:
    _start_xvfb_if_needed()
    browser = await start_browser(proxy=proxy)
    try:
        page = await browser.get("about:blank")
        return await solve_on_page(page, sitekey, siteurl, timeout,
                                   action=action, cdata=cdata)
    finally:
        browser.stop()


def solve(sitekey: str, siteurl: str, timeout: int = 45,
          action: Optional[str] = None, cdata: Optional[str] = None,
          proxy: Optional[str] = None) -> str:
    """One-shot: cold Chrome, one token, Chrome closed again.

    Kept for the CLI path and for tests.  A farm should use `service.py`, which
    holds the browser open and pays the cold start once.
    """
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return asyncio.run(_solve(sitekey, siteurl, timeout, action, cdata, proxy))


if __name__ == "__main__":
    import sys

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a.split("=", 1)[0].lstrip("-"): a.split("=", 1)[1]
             for a in sys.argv[1:] if a.startswith("--") and "=" in a}
    if len(args) < 2:
        print("Usage: python solver.py <sitekey> <siteurl> [timeout] "
              "[--action=register] [--cdata=<nonce>] [--proxy=host:port]")
        sys.exit(1)

    try:
        token = solve(
            args[0], args[1],
            int(args[2]) if len(args) > 2 else 45,
            action=flags.get("action"),
            cdata=flags.get("cdata"),
            proxy=flags.get("proxy"),
        )
        print(token)
    except Exception as error:  # noqa: BLE001
        print(f"[solver] {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(2)
