# language: Python, file: tools/_tsprobe.py
"""Ad-hoc diagnostic: drive the vendored solver in-process against a live site.

    python tools/_tsprobe.py <sitekey> <siteurl> [action] [cdata]

Prints what the widget did at each step -- landing URL, iframe geometry, error
codes -- so a live failure can be read instead of guessed at.  Not part of the
registrar; the service wraps the same `solve_on_page`.
"""

import asyncio
import json
import sys
import time

sys.path.insert(0, __file__.rsplit("tools", 1)[0])

from tools.turnstile.solver import start_browser  # noqa: E402


async def main():
    sitekey, siteurl = sys.argv[1], sys.argv[2]
    action = sys.argv[3] if len(sys.argv) > 3 else None
    cdata = sys.argv[4] if len(sys.argv) > 4 else None

    t0 = time.time()
    browser = await start_browser()
    print(f"[probe] chrome up in {time.time() - t0:.1f}s")
    page = await browser.get("about:blank")

    t1 = time.time()
    await page.get(siteurl)
    print(f"[probe] navigated to {page.target.url} in {time.time() - t1:.1f}s")

    probe = await page.evaluate("""
        JSON.stringify({
            url: location.href,
            title: document.title,
            hasTurnstileApi: typeof turnstile !== 'undefined',
            widgets: document.querySelectorAll('[name="cf-turnstile-response"]').length,
            iframes: [...document.querySelectorAll('iframe')]
                        .map(f => f.src || f.getAttribute('src') || 'no-src'),
            bodyLen: document.body ? document.body.innerHTML.length : -1,
        })
    """)
    print("[probe] page:", probe)

    try:
        from tools.turnstile.solver import solve_on_page
        t2 = time.time()

        async def watch():
            """Timeline of the injected widget: what appears, and when."""
            while True:
                try:
                    raw = await page.evaluate("""
                        JSON.stringify({
                            t: Math.round(performance.now()),
                            api: typeof turnstile !== 'undefined',
                            loadFired: typeof window._tsLoad === 'function'
                                       && !!window._tsLoadFired,
                            box: !!document.querySelector('#_ts_box'),
                            inputs: document.querySelectorAll(
                                '[name="cf-turnstile-response"]').length,
                            value: (document.querySelector(
                                '#_ts_box [name="cf-turnstile-response"]')
                                || {}).value || null,
                            shadow: !!window._tsShadowRoot,
                            err: window._tsError || null,
                        })
                    """)
                    print(f"[watch] +{time.time() - t2:6.1f}s {raw}", flush=True)
                except Exception as error:  # noqa: BLE001
                    print(f"[watch] +{time.time() - t2:6.1f}s eval failed: "
                          f"{type(error).__name__}", flush=True)
                await asyncio.sleep(2)

        watcher = asyncio.create_task(watch())
        try:
            token = await solve_on_page(page, sitekey, siteurl, timeout=90,
                                        action=action, cdata=cdata)
        finally:
            watcher.cancel()
        print(f"[probe] TOKEN in {time.time() - t2:.1f}s len={len(token)}")
        print("[probe] head:", token[:48])
    except Exception as error:  # noqa: BLE001
        print(f"[probe] FAIL {type(error).__name__}: {error}")
        state = await page.evaluate("""
            JSON.stringify({
                url: location.href,
                error: window._tsError || null,
                token: window._tsToken ? 'present' : null,
                widgets: document.querySelectorAll('[name="cf-turnstile-response"]').length,
                iframes: [...document.querySelectorAll('iframe')].map(f => f.src || 'no-src'),
            })
        """)
        print("[probe] state:", state)
    finally:
        try:
            browser.stop()
        except Exception:  # noqa: BLE001
            pass


asyncio.run(main())
