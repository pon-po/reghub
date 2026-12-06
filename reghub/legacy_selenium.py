# language: Python, file: reghub/legacy_selenium.py
"""The Chrome chain, kept whole and deliberately unused.

This is the registration path as it existed before the switch to plain HTTPS:
driver startup, CDP asset blocking, the selector registry, the hydration gate,
the preflight reload, the dashboard walk and the key form. It produced every
account that was in output.txt at the time of the switch, so it is not deleted
-- if the server ever renders something an HTTP client cannot replay (a
Turnstile-gated build, a form that stops being server-rendered), this is the
only thing on the machine that can still push an account through.

Nothing imports it. `python register.py` never reaches it. It is here as a
working reference, one class holding what used to be four modules
(browser + selectors + flow + the browser half of the engine).

To use it, in a scratch script:

    from reghub.legacy_selenium import SeleniumRegistrar
    from reghub.mail import TempMailClient
    from reghub.proxy import parse_proxy_line

    reg = SeleniumRegistrar(parse_proxy_line("socks5://host:port"))
    with reg:
        mail = TempMailClient()
        print(reg.register_one(mail, 1))
"""

import json
import re
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import ElementClickInterceptedException
from selenium.common.exceptions import TimeoutException
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from .config import (
    ACCOUNT_PASSWORD, CAPTCHA_TEXT_HINT, EMAIL_TAKEN_HINT, LOGIN_URL,
    MAX_EMAIL_RETRIES, NETWORK_BLOCK_HINTS, SIGNUPS_PAUSED_HINT, USER_AGENT,
    VERCEL_CHECKPOINT_HINT,
)
from .errors import (
    AttemptFailed, CaptchaRequired, ProxyDead, SelectorMiss, SignupsPaused,
)
from .log import dump_page, log, log_raw, mark
from .mail import TempMailClient
from .proxy import Proxy

# ============================== TIME BUDGETS ==============================
# Chrome-specific and unused by the live path; they live here so config.py
# describes only what the HTTP chain actually spends.

TARGET_URL = LOGIN_URL
WAIT_TIMEOUT = 15            # WebDriverWait default
HYDRATE_TIMEOUT = 30         # React must attach props within this; a live
                             # tunnel hydrates in under a second, a dying one
                             # never does -- so this is a false-negative cap,
                             # not a speed budget.
PAGE_LOAD_TIMEOUT = 20       # a dead SOCKS5 stalls DOMContentLoaded on a
                             # render-blocking stylesheet that never arrives
ASSET_GATE_TIMEOUT = 10      # if no JS bundle lands in this window, the proxy
                             # served the document and closed

CAPTCHA_IFRAME_SELECTOR = "iframe[src*='challenges.cloudflare.com']"

# Chrome net errors that mean the SOCKS5 tunnel itself died mid-flight.
PROXY_ERROR_MARKERS = (
    "err_proxy_connection_failed",
    "err_tunnel_connection_failed",
    "err_socks_connection_failed",
    "err_socket_not_connected",
    "err_connection_reset",
    "err_connection_closed",
    "err_connection_refused",
    "err_connection_timed_out",
    "err_empty_response",
    "err_timed_out",
    "err_address_unreachable",
    "err_name_not_resolved",
    "err_internet_disconnected",
    "err_network_changed",
    "err_quic_protocol_error",
    "err_ssl_protocol_error",
    "err_ssl_connection_error",
    "err_content_length_mismatch",
    "err_http2_protocol_error",
)

# Text Chrome puts in its own navigation-error page.
CHROME_ERROR_PAGE_MARKERS = (
    "this site can't be reached",
    "this site can\u2019t be reached",
    "this page isn't working",
    "this page isn\u2019t working",
    "the connection was reset",
    "refused to connect",
    "took too long to respond",
    "check your internet connection",
)


# ============================== SELECTOR REGISTRY ==============================
# Priority: data-analytics -> name/href/placeholder/type -> exact text.
# No CSS class selectors: classes are presentation only and drift on deploy.

def xpath_literal(s: str) -> str:
    if "'" not in s:
        return f"'{s}'"
    if '"' not in s:
        return f'"{s}"'
    parts = s.split("'")
    return 'concat(' + ', "\'", '.join(f"'{p}'" for p in parts) + ')'


# Step 1 -- "Sign up" tab. A button[type=button] wrapping a span with the text.
SIGNUP_CANDIDATES = [
    (By.XPATH, "//button[@type='button'][.//span[normalize-space()='Sign up']]"),
    (By.XPATH, "//button[@type='button'][normalize-space()='Sign up']"),
]

# Step 2 -- 18+ checkbox. Click the input, not the label (headless quirk).
AGE_LABEL_TEXT = "I confirm that I am at least 18 years old."
AGE_LABEL_XPATH = (
    "//label[.//span[normalize-space()=" + xpath_literal(AGE_LABEL_TEXT) + "]]"
)
AGE_CHECKBOX_CANDIDATES = [
    (By.XPATH, AGE_LABEL_XPATH + "//input[@type='checkbox']"),
    (By.XPATH, "//label[.//span[contains(normalize-space(.), 'at least 18 years old')]]"
               "//input[@type='checkbox']"),
]

# Proof the checkbox actually reached React state: the form renders this
# hidden input only while the 18+ box is checked.
AGE_CONFIRMED_CANDIDATES = [
    (By.CSS_SELECTOR, 'input[name="age_confirmed"][value="1"]'),
]

# Server-action error surface. Single stable marker: role=alert + data-bordered.
ALERT_CANDIDATES = [
    (By.CSS_SELECTOR, 'p[role="alert"][data-bordered]'),
]

# Server answered `code: "account_cap"`: renders the OAuth escape hatch with a
# fixed test id. Structural, so it survives copy changes.
ACCOUNT_CAP_CANDIDATES = [
    (By.CSS_SELECTOR, '[data-testid="account-cap-oauth"]'),
]

# Step 3 -- email. Two password fields can coexist; email has one name.
EMAIL_CANDIDATES = [
    (By.CSS_SELECTOR, 'input[name="email"]'),
    (By.CSS_SELECTOR, 'input[type="email"][autocomplete="email"]'),
]

# Step 4 -- password. Trap #1: never grab input[type=password] blindly.
PASSWORD_CANDIDATES = [
    (By.CSS_SELECTOR, 'input[name="password"]'),
    (By.CSS_SELECTOR, 'input[type="password"][autocomplete="new-password"]'),
]

# Step 5 -- submit. Trap #2: "Create account" (submit) != "Create key".
SUBMIT_CANDIDATES = [
    (By.CSS_SELECTOR, 'button[type="submit"][data-analytics="login-signup"]'),
    (By.XPATH, "//button[@type='submit'][normalize-space()='Create account']"),
]

# Step 7 -- free-model consent (absent once already granted).
FREE_MODELS_CANDIDATES = [
    (By.CSS_SELECTOR, 'button[data-analytics="freemodel-consent-enable"]'),
    (By.XPATH, "//button[@type='button'][normalize-space()='Enable free models']"),
]

# Step 8 -- verify email.
VERIFY_EMAIL_CANDIDATES = [
    (By.XPATH, "//button[@type='button'][normalize-space()='Verify email']"),
]

# Step 10 -- API keys link. Trap #4: it is an <a>, not a <button>.
API_KEYS_CANDIDATES = [
    (By.CSS_SELECTOR, 'a[href="/dashboard/api-keys"]'),
    (By.XPATH, "//a[normalize-space()='Create a key']"),
]

# Step 11 -- new key. Trap #3: the label is exactly "+ New key".
NEW_KEY_CANDIDATES = [
    (By.XPATH, "//button[@type='button'][normalize-space()='+ New key']"),
]

# Step 12 -- key name input.
KEY_NAME_CANDIDATES = [
    (By.CSS_SELECTOR,
     'input[type="text"][placeholder="e.g. Cursor, Production, Side project"]'),
    (By.CSS_SELECTOR, 'input[placeholder^="e.g."]'),
]

# Step 13 -- create key. Trap #2 again: type=button, text "Create key".
CREATE_KEY_CANDIDATES = [
    (By.XPATH, "//button[@type='button'][normalize-space()='Create key']"),
]

# Step 14 -- key value. Trap #5: several <code> blocks may exist.
API_KEY_XPATH = "//code[starts-with(normalize-space(), 'thk_live_')]"

# ----- sign-in (recovery path) -----

SIGNIN_CANDIDATES = [
    (By.CSS_SELECTOR, 'button[type="submit"][data-analytics="login-signin"]'),
    (By.XPATH, "//button[@type='submit'][normalize-space()='Sign in']"),
]

SIGNIN_TOGGLE_CANDIDATES = [
    (By.XPATH, "//button[@type='button'][.//span[normalize-space()='Sign in']]"),
    (By.XPATH, "//button[@type='button'][normalize-space()='Sign in']"),
]


# ============================== THE CLASS ==============================

class SeleniumRegistrar:
    """Everything the Chrome path did, as methods on one object.

    Not referenced by the live engine. Kept because it is the proven chain of
    record and because a browser is the only tool that can pass an interactive
    challenge if the server ever starts demanding one at signup.
    """

    def __init__(self, proxy: Optional[Proxy] = None):
        self.proxy = proxy
        self.display = proxy.display() if proxy else "direct"
        self.driver: Optional[webdriver.Chrome] = None

    # ----- lifecycle -----

    def __enter__(self) -> "SeleniumRegistrar":
        self.open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def open(self) -> webdriver.Chrome:
        if self.driver is None:
            self.driver = self.start_driver()
        return self.driver

    def close(self) -> None:
        if self.driver is not None:
            try:
                self.driver.quit()
            except WebDriverException:
                pass
            self.driver = None

    def dump(self, tag: str) -> None:
        dump_page(self.driver, tag)

    def start_driver(self) -> webdriver.Chrome:
        p = self.proxy
        opts = Options()
        opts.add_argument("--headless=new")
        if p is not None:
            opts.add_argument(f"--proxy-server=socks5://{p.host_port}")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--window-size=1366,900")
        opts.add_argument("--lang=en-US")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_argument(f"--user-agent={USER_AGENT}")
        # Cut flaky-proxy load: don't block the DOM on heavy assets, don't run
        # background services that stall a slow SOCKS5 tunnel.
        opts.page_load_strategy = "eager"
        for flag in (
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-sync",
            "--disable-extensions",
            "--disable-notifications",
            "--metrics-recording-only",
            "--no-first-run",
            "--mute-audio",
        ):
            opts.add_argument(flag)
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)

        drv = webdriver.Chrome(options=opts)
        # A dead free SOCKS5 stalls DOMContentLoaded on a render-blocking
        # stylesheet that never arrives. Short cap; the asset gate is the test.
        drv.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
        try:
            drv.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"},
            )
            drv.execute_cdp_cmd("Network.enable", {})
            drv.execute_cdp_cmd(
                "Network.setBlockedURLs",
                {"urls": ["*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.svg",
                          "*.woff", "*.woff2", "*.ttf", "*.mp4", "*.webm"]},
            )
        except WebDriverException:
            pass
        return drv

    # ----- page introspection -----

    def page_state(self) -> dict:
        """Structural snapshot: tells a rendered app from a Chrome error page."""
        try:
            return self.driver.execute_script("""
                var b = document.body || {};
                var txt = (b.innerText || '').toLowerCase();
                var code = '';
                var e = document.querySelector('.error-code, #error-code');
                if (e && e.innerText) code = e.innerText.trim();
                if (!code) {
                    var m = txt.match(/net::(err_[a-z0-9_]+)/) || txt.match(/(err_[a-z0-9_]+)/);
                    if (m) code = 'net::' + m[1];
                }
                return {
                    state: document.readyState,
                    url: location.href,
                    title: (document.title || '').slice(0, 80),
                    inputs: document.querySelectorAll('input').length,
                    scripts: document.querySelectorAll('script[src]').length,
                    bodyLen: (b.innerText || '').length,
                    errorCode: code,
                    text: txt.slice(0, 300)
                };
            """) or {}
        except WebDriverException:
            return {}

    def detect_page_error(self) -> Optional[str]:
        """Return the Chrome net error if the document is Chrome's error page."""
        st = self.page_state()
        if not st:
            return None
        code = (st.get("errorCode") or "").lower()
        if code.startswith("net::"):
            return code
        text = st.get("text") or ""
        for marker in CHROME_ERROR_PAGE_MARKERS:
            if marker in text:
                return f"chrome error page ({code or 'no error code'})"
        return None

    @staticmethod
    def _blank_page_reason(st: dict) -> Optional[str]:
        """Explain a document that loaded but has no app UI at all."""
        if not st:
            return None
        body = st.get("bodyLen") or 0
        scripts = st.get("scripts") or 0
        if body == 0:
            return (
                "app shell loaded but rendered nothing "
                f"(0 chars of text, scripts={scripts}) -- JS assets did not load "
                "over this proxy"
            )
        if scripts == 0 and body < 500:
            return (
                f"no app scripts and only {body}c of text -- Chrome error page or "
                "proxy dropped the document"
            )
        return None

    def asset_stats(self) -> dict:
        """Resource Timing summary, restricted to what actually matters.

        Blocked images/fonts and cache hits also report zero transfer size, so a
        raw zero-count lies. What counts is whether the JS bundle arrived.
        """
        try:
            return self.driver.execute_script("""
                var res = performance.getEntriesByType('resource');
                var scTotal = 0, scLoaded = 0, cssLoaded = 0, loaded = 0;
                for (var i = 0; i < res.length; i++) {
                    var e = res[i];
                    var has = e.decodedBodySize > 0;
                    if (has) loaded++;
                    if (e.initiatorType === 'script') {
                        scTotal++;
                        if (has) scLoaded++;
                    } else if (e.initiatorType === 'link' && has) {
                        cssLoaded++;
                    }
                }
                return {
                    entries: res.length,
                    loaded: loaded,
                    scriptsSeen: scTotal,
                    scriptsLoaded: scLoaded,
                    cssLoaded: cssLoaded,
                    domScripts: document.querySelectorAll('script[src]').length
                };
            """) or {}
        except WebDriverException:
            return {}

    @staticmethod
    def _transport_dead_reason(assets: dict) -> Optional[str]:
        """Name a proxy that delivered the document but none of the JS."""
        if not assets:
            return None
        dom = assets.get("domScripts") or 0
        seen = assets.get("scriptsSeen") or 0
        got = assets.get("scriptsLoaded") or 0
        css = assets.get("cssLoaded") or 0

        if dom >= 3 and seen >= 3 and got == 0:
            return (
                f"tunnel died after the document: 0 of {dom} JS bundles arrived "
                f"({css} stylesheets ok) -- proxy closes after one response"
            )
        if dom >= 3 and got == 0 and css >= 2:
            return (
                f"JS never loaded over this proxy (0 of {dom} bundles; "
                f"{css} stylesheets ok) -- HTML only, React cannot boot"
            )
        if dom >= 4 and got * 2 < dom:
            return f"tunnel degraded: only {got} of {dom} JS bundles arrived"
        return None

    def _visible_text(self) -> str:
        try:
            return (self.driver.execute_script(
                "return document.body.innerText") or "").lower()
        except WebDriverException:
            return ""

    # ----- navigation and input -----

    def safe_get(self, url: str) -> None:
        """Navigate; tolerate a slow renderer, surface a dead proxy distinctly."""
        try:
            self.driver.get(url)
        except TimeoutException:
            # eager load already fired DOMContentLoaded; let the caller's waits
            # decide whether the page is actually usable.
            pass
        except WebDriverException as e:
            msg = str(e).lower()
            if any(marker in msg for marker in PROXY_ERROR_MARKERS):
                raise ProxyDead(str(e).splitlines()[0][:160])
            raise

        err = self.detect_page_error()
        if err:
            raise ProxyDead(f"{err} while loading {url}")

    def safe_click(self, el) -> None:
        self.driver.execute_script(
            "arguments[0].scrollIntoView({block:'center'});", el)
        try:
            el.click()
        except (ElementClickInterceptedException, WebDriverException):
            self.driver.execute_script("arguments[0].click();", el)

    def click_candidates(self, candidates: list, desc: str,
                         timeout: int = WAIT_TIMEOUT, required: bool = True):
        total = len(candidates)
        for i, (by, val) in enumerate(candidates):
            t = timeout if i == total - 1 else 6
            try:
                el = WebDriverWait(self.driver, t).until(
                    EC.element_to_be_clickable((by, val)))
                self.safe_click(el)
                if i > 0:
                    log_raw(f"SELECTOR_FALLBACK: {desc} -> {val}")
                return el
            except (TimeoutException, WebDriverException):
                if i < total - 1:
                    log_raw(f"SELECTOR_MISS: {desc} candidate#{i} {val}")
        if required:
            raise SelectorMiss(desc)
        log_raw(f"SELECTOR_MISS: {desc} (all candidates failed, optional -- continue)")
        return None

    def click_when_enabled(self, candidates: list, desc: str,
                           timeout: int = WAIT_TIMEOUT):
        """Click a button only once it is really active.

        Trap #6: the class string `disabled:opacity-60` is always present, so
        the only trustworthy signals are `disabled` and `aria-disabled`.
        """
        def ready(d):
            for by, val in candidates:
                try:
                    els = d.find_elements(by, val)
                except WebDriverException:
                    continue
                for el in els:
                    try:
                        if not el.is_displayed() or not el.is_enabled():
                            continue
                        if (el.get_attribute("aria-disabled") or "").lower() == "true":
                            continue
                        return el
                    except WebDriverException:
                        continue
            return False

        try:
            el = WebDriverWait(self.driver, timeout).until(ready)
        except TimeoutException:
            raise SelectorMiss(f"{desc} (never became enabled)")
        self.safe_click(el)
        return el

    def fill_field(self, candidates: list, text: str, desc: str):
        """Fill an input using the registry's primary selector, then fallback.

        Clearing follows the registry: focus, select-all, delete -- not
        clear(), which on React-controlled inputs can leave the old value in
        component state.
        """
        el = None
        for i, (by, val) in enumerate(candidates):
            t = WAIT_TIMEOUT if i == 0 else 6
            try:
                el = WebDriverWait(self.driver, t).until(
                    EC.visibility_of_element_located((by, val)))
                if i > 0:
                    log_raw(f"SELECTOR_FALLBACK: {desc} -> {val}")
                break
            except (TimeoutException, WebDriverException):
                if i < len(candidates) - 1:
                    log_raw(f"SELECTOR_MISS: {desc} candidate#{i} {val}")
                el = None
        if el is None:
            raise SelectorMiss(desc)

        self.driver.execute_script(
            "arguments[0].scrollIntoView({block:'center'});", el)
        self.safe_click(el)
        el.send_keys(Keys.CONTROL, "a")
        el.send_keys(Keys.DELETE)
        el.send_keys(text)
        return el

    # ----- signup view -----

    def _find_visible(self, candidates: list):
        for by, val in candidates:
            try:
                els = self.driver.find_elements(by, val)
            except WebDriverException:
                continue
            for el in els:
                try:
                    if el.is_displayed():
                        return el
                except WebDriverException:
                    continue
        return None

    def _signup_mode(self) -> bool:
        """Signup view is selected (age checkbox / invite field rendered)."""
        return bool(
            self.driver.find_elements(By.CSS_SELECTOR, 'input[type="checkbox"]')
            or self.driver.find_elements(By.CSS_SELECTOR, 'input[name="invite_code"]')
        )

    def _signup_ready(self) -> bool:
        """Signup view AND its inputs mounted.

        Both views have email+password, so the inputs alone do NOT prove signup
        mode. The 18+ checkbox (or the invite field) is the discriminator.
        """
        return (self._signup_mode()
                and self._find_visible(EMAIL_CANDIDATES) is not None
                and self._find_visible(PASSWORD_CANDIDATES) is not None)

    def _hydrated(self) -> bool:
        """True once React has attached props to the Sign up button."""
        js = """
            var el = arguments[0];
            if (!el) return false;
            var k = Object.keys(el);
            for (var i = 0; i < k.length; i++) {
                if (k[i].indexOf('__reactFiber$') === 0 ||
                    k[i].indexOf('__reactProps$') === 0) return true;
            }
            return false;
        """
        for by, val in SIGNUP_CANDIDATES:
            try:
                els = self.driver.find_elements(by, val)
            except WebDriverException:
                continue
            for el in els:
                try:
                    if self.driver.execute_script(js, el):
                        return True
                except WebDriverException:
                    continue
        return False

    def _captcha_branch(self) -> bool:
        """True when the signup view shows the Turnstile gate instead of the form."""
        try:
            if self.driver.find_elements(By.CSS_SELECTOR, CAPTCHA_IFRAME_SELECTOR):
                return True
            if self.driver.find_elements(By.NAME, "cf-turnstile-response"):
                return True
        except WebDriverException:
            return False
        return CAPTCHA_TEXT_HINT in self._visible_text()

    def _precheck_need_captcha(self, timeout: int = 20) -> Optional[bool]:
        """Ask the exact endpoint the app asks, with the page's own fingerprint."""
        try:
            self.driver.set_script_timeout(timeout)
            res = self.driver.execute_async_script("""
                var done = arguments[arguments.length - 1];
                var el = document.querySelector('input[name="device_fingerprint"]');
                var fp = el ? el.value : '';
                fetch('/api/auth/signup-precheck?fp=' + encodeURIComponent(fp))
                  .then(function (r) { return r.text().then(function (t) {
                      done({status: r.status, body: t});
                  }); })
                  .catch(function (e) { done({status: 0, body: String(e)}); });
            """)
        except WebDriverException as e:
            log_raw(f"PRECHECK_SKIPPED: {str(e).splitlines()[0][:120]}")
            return None
        if not res or res.get("status") != 200:
            log_raw(f"PRECHECK_SKIPPED: http={res.get('status') if res else '?'}")
            return None
        try:
            return bool(json.loads(res.get("body") or "{}").get("needCaptcha"))
        except ValueError:
            log_raw("PRECHECK_SKIPPED: non-json body")
            return None

    def open_signup_form(self, timeout: int = WAIT_TIMEOUT) -> None:
        """Ensure the signup view is active and fully mounted."""
        if self._signup_ready():
            return

        try:
            WebDriverWait(self.driver, max(timeout, HYDRATE_TIMEOUT)).until(
                lambda d: self._signup_mode() or self._hydrated())
        except TimeoutException:
            err = self.detect_page_error()
            if err:
                raise ProxyDead(f"{err} during signup activation")
            st = self.page_state()
            blank = self._blank_page_reason(st)
            if blank:
                raise ProxyDead(blank)
            dead = self._transport_dead_reason(self.asset_stats())
            if dead:
                raise ProxyDead(dead)
            raise AttemptFailed(
                "page never hydrated: Sign up button has no React props "
                f"(inputs={st.get('inputs')}, scripts={st.get('scripts')}, "
                f"body={st.get('bodyLen')}c)")

        def activate(d):
            if self._signup_mode():
                return True
            for by, val in SIGNUP_CANDIDATES:
                try:
                    els = d.find_elements(by, val)
                except WebDriverException:
                    continue
                for el in els:
                    try:
                        if (el.get_attribute("aria-disabled") or "").lower() == "true":
                            continue
                        d.execute_script("arguments[0].click();", el)
                    except WebDriverException:
                        continue
                    if self._signup_mode():
                        return True
            return False

        try:
            WebDriverWait(self.driver, timeout).until(activate)
        except TimeoutException:
            err = self.detect_page_error()
            st = self.page_state()
            if err:
                raise ProxyDead(f"{err} during signup activation")
            blank = self._blank_page_reason(st)
            if blank:
                raise ProxyDead(blank)
            raise AttemptFailed(
                "signup tab clicked but the signup view never appeared "
                f"(inputs={st.get('inputs')}, body={st.get('bodyLen')}c, "
                f"state={st.get('state')})")

        try:
            WebDriverWait(self.driver, timeout).until(lambda d: self._signup_ready())
        except TimeoutException:
            # Captcha branch: the form is replaced by the Turnstile widget, so
            # email/password never mount. Must be named, not waited on again.
            if self._captcha_branch():
                raise CaptchaRequired(
                    "signup view is gated by Cloudflare Turnstile "
                    "(needCaptcha=true); email/password fields are not rendered")
            st = self.page_state()
            raise AttemptFailed(
                "signup view active but inputs never mounted "
                f"(inputs={st.get('inputs')}, body={st.get('bodyLen')}c)")

    def ensure_age_checkbox(self) -> None:
        inp = None
        for i, (by, val) in enumerate(AGE_CHECKBOX_CANDIDATES):
            try:
                inp = WebDriverWait(self.driver, WAIT_TIMEOUT if i == 0 else 6).until(
                    EC.presence_of_element_located((by, val)))
                if i > 0:
                    log_raw("SELECTOR_FALLBACK: age checkbox -> loose label match")
                break
            except (TimeoutException, WebDriverException):
                log_raw(f"SELECTOR_MISS: age checkbox candidate#{i}")
                inp = None
        if inp is None:
            raise SelectorMiss("age checkbox (18+ label)")

        if inp.is_selected():
            return
        self.safe_click(inp)  # always the input -- headless ignores label clicks
        if not inp.is_selected():
            try:
                lbl = self.driver.find_element(By.XPATH, AGE_LABEL_XPATH)
                self.driver.execute_script("arguments[0].click();", lbl)
            except WebDriverException:
                pass
        if not inp.is_selected():
            raise AttemptFailed("age checkbox could not be selected")

        # The checkbox is a controlled React input. `is_selected()` only proves
        # the DOM property flipped; the server needs the hidden
        # `age_confirmed=1` input that React emits from state.
        try:
            WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located(AGE_CONFIRMED_CANDIDATES[0]))
        except TimeoutException:
            try:
                self.driver.execute_script("arguments[0].click();", inp)
                WebDriverWait(self.driver, 3).until(
                    EC.presence_of_element_located(AGE_CONFIRMED_CANDIDATES[0]))
            except (TimeoutException, WebDriverException):
                raise AttemptFailed(
                    "18+ checkbox did not reach React state: no "
                    "input[name=age_confirmed] after click -- submit would be "
                    "blocked client-side")

    def signup_gate(self) -> None:
        """Prove the signup form is reachable BEFORE an email is spent."""
        if SIGNUPS_PAUSED_HINT in self._visible_text():
            raise SignupsPaused("login page reports 'New sign-ups are paused'")

        self.open_signup_form()

        if SIGNUPS_PAUSED_HINT in self._visible_text():
            raise SignupsPaused("login page reports 'New sign-ups are paused'")

        if self._captcha_branch():
            raise CaptchaRequired("Turnstile widget present instead of the form")

        need = self._precheck_need_captcha()
        if need:
            raise CaptchaRequired(
                "signup-precheck says needCaptcha=true for this fingerprint/ip")
        log_raw(f"PRECHECK: needCaptcha={need}")

    def do_signup(self, email: str, navigate: bool = True) -> None:
        if navigate:
            self.safe_get(TARGET_URL)
        self.open_signup_form()
        self.ensure_age_checkbox()
        self.fill_field(EMAIL_CANDIDATES, email, "email input")
        self.fill_field(PASSWORD_CANDIDATES, ACCOUNT_PASSWORD, "password input")
        self.click_when_enabled(SUBMIT_CANDIDATES, "submit Create account")

    def wait_outcome(self, timeout: int = 30):
        """Return (code, detail). Reads rendered text, not page_source.

        Structural checks win over text: the server's `account_cap` response is
        identified by its `data-testid="account-cap-oauth"` escape hatch, which
        copy changes cannot break.
        """
        def check(d):
            if d.find_elements(*ACCOUNT_CAP_CANDIDATES[0]):
                return ("network_blocked", "account_cap (network/device limit)")
            if SIGNUPS_PAUSED_HINT in self._visible_text():
                raise SignupsPaused("'New sign-ups are paused' rendered after submit")
            text = self._visible_text()
            if EMAIL_TAKEN_HINT in text:
                return ("email_taken", EMAIL_TAKEN_HINT)
            for hint in NETWORK_BLOCK_HINTS:
                if hint in text:
                    return ("network_blocked", hint)
            if self._captcha_branch():
                raise CaptchaRequired("captcha demanded at submit time")
            if "/dashboard" in d.current_url.lower():
                return ("dashboard", "")
            return False

        try:
            return WebDriverWait(self.driver, timeout).until(check)
        except TimeoutException:
            detail = ""
            try:
                alerts = self.driver.find_elements(*ALERT_CANDIDATES[0])
                if alerts:
                    detail = f" alert={alerts[0].text[:160]!r}"
            except WebDriverException:
                pass
            st = self.page_state()
            raise AttemptFailed(
                "registration outcome not detected"
                f"{detail} (url={self.driver.current_url}, inputs={st.get('inputs')}, "
                f"body={st.get('bodyLen')}c)")

    # ----- dashboard -----

    def enable_free_models(self) -> bool:
        el = self.click_candidates(FREE_MODELS_CANDIDATES,
                                   "freemodel consent", required=False)
        return el is not None

    def click_verify_email(self) -> bool:
        el = self.click_candidates(VERIFY_EMAIL_CANDIDATES,
                                   "verify email", required=False)
        return el is not None

    def open_verify_link(self, link: str) -> None:
        self.safe_get(link)
        try:
            WebDriverWait(self.driver, WAIT_TIMEOUT * 2).until(
                lambda d: "/dashboard" in d.current_url.lower())
        except TimeoutException:
            raise AttemptFailed(
                f"verify link did not reach /dashboard (url={self.driver.current_url})")

    def go_api_keys(self) -> None:
        self.click_candidates(API_KEYS_CANDIDATES, "api-keys nav")
        self._open_keys_route()

    def _has_any(self, candidates: list) -> bool:
        for by, val in candidates:
            try:
                for el in self.driver.find_elements(by, val):
                    if el.is_displayed():
                        return True
            except WebDriverException:
                continue
        return False

    def wait_past_checkpoint(self, timeout: int = 25) -> bool:
        """True when the body is the app, not Vercel's interception page."""
        def clear(d):
            try:
                body = (d.execute_script(
                    "return document.body.innerText") or "").lower()
            except WebDriverException:
                return False
            return VERCEL_CHECKPOINT_HINT not in body

        try:
            return WebDriverWait(self.driver, timeout, poll_frequency=0.5).until(clear)
        except TimeoutException:
            return False

    def _open_keys_route(self) -> None:
        """Settle on /dashboard/api-keys with the "+ New key" control there.

        Trap #15: the route can resolve while the page is still a checkpoint or
        an unhydrated skeleton. The control is the real success signal.
        """
        def ready(d):
            return ("/dashboard/api-keys" in d.current_url.lower()
                    and self._has_any(NEW_KEY_CANDIDATES))

        try:
            WebDriverWait(self.driver, WAIT_TIMEOUT * 2).until(ready)
            return
        except TimeoutException:
            pass

        for attempt in range(3):
            if not self.wait_past_checkpoint(25):
                log_raw(f"API-KEYS: vercel checkpoint persists (try {attempt + 1})")
            self.safe_get("https://tokenharbor.ai/dashboard/api-keys")
            try:
                WebDriverWait(self.driver, WAIT_TIMEOUT * 2).until(ready)
                log_raw("API-KEYS: rendered after reload")
                return
            except TimeoutException:
                st = self.page_state()
                log_raw(f"API-KEYS: still not interactive (url={self.driver.current_url}, "
                        f"body={st.get('bodyLen')}c)")
        raise AttemptFailed("dashboard/api-keys never rendered "
                            "('+ New key' absent after 3 reloads)")

    def read_api_keys(self) -> list:
        """Every thk_live_ code currently on the page (Trap #5: may be several)."""
        out = []
        for el in self.driver.find_elements(By.XPATH, API_KEY_XPATH):
            try:
                t = (el.text or el.get_attribute("textContent") or "").strip()
            except WebDriverException:
                continue
            mt = re.match(r"(thk_live_[A-Za-z0-9_\-]+)", t)
            if mt and mt.group(1) not in out:
                out.append(mt.group(1))
        return out

    def read_api_key(self, before=None, timeout: int = WAIT_TIMEOUT * 2) -> str:
        """Wait for a thk_live_ code that was NOT present before creating the key."""
        baseline = set(before or ())

        def check(d):
            for code in self.read_api_keys():
                if code not in baseline:
                    return code
            return False

        try:
            return WebDriverWait(self.driver, timeout).until(check)
        except TimeoutException:
            raise SelectorMiss("api key code element (prefix thk_live_)")

    def create_api_key(self, name: str) -> str:
        before = set(self.read_api_keys())
        self.click_candidates(NEW_KEY_CANDIDATES, "+ New key")
        self.fill_field(KEY_NAME_CANDIDATES, name, "key name input")
        self.click_candidates(CREATE_KEY_CANDIDATES, "Create key")
        return self.read_api_key(before)

    # ----- sign-in (recovery path) -----

    def signin(self, email: str, password: str) -> None:
        """Sign in with known credentials and land on /dashboard."""
        self.safe_get(TARGET_URL)
        WebDriverWait(self.driver, HYDRATE_TIMEOUT).until(lambda d: self._hydrated())
        if self._signup_mode():
            self.click_candidates(SIGNIN_TOGGLE_CANDIDATES, "sign-in toggle")
            WebDriverWait(self.driver, WAIT_TIMEOUT).until(
                lambda d: not self._signup_mode())

        self.fill_field(EMAIL_CANDIDATES, email, "email input")
        self.fill_field(PASSWORD_CANDIDATES, password, "password input")
        self.click_when_enabled(SIGNIN_CANDIDATES, "submit Sign in")

        def landed(d):
            if "/dashboard" in d.current_url.lower():
                return True
            text = self._visible_text()
            if "incorrect email or password" in text or "invalid credentials" in text:
                raise AttemptFailed("sign-in rejected: wrong password for this email")
            return False

        WebDriverWait(self.driver, HYDRATE_TIMEOUT * 2).until(landed)

    # ----- preflight -----

    def preflight_login(self) -> None:
        """Load the login page and prove the app actually rendered.

        Two passes, because a free exit that chokes on the first burst of 17
        bundles usually serves the rest on a reload. A tunnel that answered the
        document and closed is not retried: it proved it will not open a second
        connection, and a reload only spends the timeout.
        """
        for attempt in (1, 2):
            try:
                self._preflight_pass()
                return
            except ProxyDead as e:
                if attempt == 2 or self._hopeless_tunnel(str(e)):
                    raise
                log_raw(f"PREFLIGHT: {str(e)[:120]} -> one reload on the same exit")

    @staticmethod
    def _hopeless_tunnel(msg: str) -> bool:
        """A tunnel that closed after the document will not open for a reload."""
        return ("closes after one response" in msg
                or "proxy answered the document" in msg)

    def _preflight_pass(self) -> None:
        self.safe_get(TARGET_URL)

        # Cheapest, earliest proxy test: did any JS bundle land at all?
        try:
            WebDriverWait(self.driver, ASSET_GATE_TIMEOUT).until(
                lambda d: (self.asset_stats().get("scriptsLoaded") or 0) > 0)
        except TimeoutException:
            err = self.detect_page_error()
            if err:
                raise ProxyDead(f"{err} (no JS delivered)")
            assets = self.asset_stats()
            st = self.page_state()
            raise ProxyDead(
                f"no JS bundle within {ASSET_GATE_TIMEOUT}s: 0/"
                f"{assets.get('domScripts', '?')} scripts, "
                f"{assets.get('cssLoaded', '?')} css, body={st.get('bodyLen')}c "
                "-- proxy answered the document and closed")

        try:
            WebDriverWait(self.driver, WAIT_TIMEOUT).until(
                EC.presence_of_element_located(SIGNUP_CANDIDATES[0]))
        except TimeoutException:
            err = self.detect_page_error()
            if err:
                raise ProxyDead(f"{err} (login page never rendered)")
            st = self.page_state()
            dead = self._transport_dead_reason(self.asset_stats())
            if dead:
                raise ProxyDead(dead)
            blank = self._blank_page_reason(st)
            if blank:
                raise ProxyDead(blank)
            raise AttemptFailed(
                "login page rendered without the Sign up tab "
                f"(inputs={st.get('inputs')}, body={st.get('bodyLen')}c, "
                f"state={st.get('state')})")

        # HTML alone proves nothing: the tab is server-rendered and inert until
        # React attaches handlers. Require that before spending an email.
        try:
            WebDriverWait(self.driver, HYDRATE_TIMEOUT).until(
                lambda d: self._hydrated())
        except TimeoutException:
            st = self.page_state()
            assets = self.asset_stats()
            dead = self._transport_dead_reason(assets)
            if dead:
                raise ProxyDead(dead)
            raise AttemptFailed(
                "page never hydrated within "
                f"{HYDRATE_TIMEOUT}s (inputs={st.get('inputs')}, "
                f"body={st.get('bodyLen')}c, assets="
                f"{assets.get('loaded', '?')}/{assets.get('entries', '?')})")
        log(0, "preflight", None, self.display, "OK",
            "login page loaded, hydrated "
            f"({self.asset_stats().get('scriptsLoaded', '?')}/"
            f"{self.asset_stats().get('domScripts', '?')} js, "
            f"{self.asset_stats().get('cssLoaded', '?')} css)")

    # ----- the whole account -----

    def register_one(self, mail: TempMailClient, n: int, email: str = ""):
        """Returns ("success", api_key, email) or ("network_blocked", None, email)."""
        from .httpflow import wait_for_verify_link

        disp = self.display
        self.preflight_login()

        mark(1, "signup-tab")
        self.signup_gate()
        log(n, "signup-ready", None, disp, "OK", "form mounted, no captcha")

        collisions = 0
        captcha_domains = 0
        for attempt in range(MAX_EMAIL_RETRIES):
            if attempt or not email:
                email = mail.create_address(self.proxy)
                log(n, "email", email, disp, "OK")

            mark(1, "signup-tab")
            mark(2, "age-checkbox")
            mark(3, "email-field")
            mark(4, "password-field")
            mark(5, "create-account")
            self.do_signup(email, navigate=(attempt > 0))
            try:
                outcome, detail = self.wait_outcome()
            except CaptchaRequired as e:
                captcha_domains += 1
                mail.mark_blocked(email)
                log(n, "signup", email, disp, "FAIL",
                    f"captcha after submit ({e}) -> mail domain retired")
                if captcha_domains >= len(mail.backends):
                    raise
                continue

            if outcome == "email_taken":
                collisions += 1
                log(n, "signup", email, disp, "FAIL",
                    f"email collision ({detail}) -> new address")
                continue
            if outcome == "network_blocked":
                log(n, "signup", email, disp, "FAIL", f"{detail} -> new proxy")
                return ("network_blocked", None, email)
            if outcome == "dashboard":
                log(n, "signup", email, disp, "OK", "dashboard reached")
                break
        else:
            if collisions >= MAX_EMAIL_RETRIES:
                raise AttemptFailed(
                    f"{collisions}/{MAX_EMAIL_RETRIES} fresh addresses all "
                    "reported 'already on board'")
            raise AttemptFailed("email-taken retries exhausted")

        mark(7, "enable-free-models")
        if self.enable_free_models():
            log(n, "consent", email, disp, "OK", "free models enabled")
        else:
            log(n, "consent", email, disp, "SKIP", "button absent")

        mark(8, "verify-email")
        if not self.click_verify_email():
            raise AttemptFailed("Verify email button not found; no mail to poll")
        log(n, "verify-click", email, disp, "OK")

        mark(9, "poll-mailbox")
        link = wait_for_verify_link(mail, email, n, disp)
        if not link:
            raise AttemptFailed("verify email not received within 5 min")
        log(n, "verify-link", email, disp, "OK")

        self.open_verify_link(link)
        log(n, "verify-redirect", email, disp, "OK", "dashboard")

        if self.enable_free_models():
            log(n, "consent", email, disp, "OK", "free models enabled after verify")

        mark(10, "api-keys-nav")
        try:
            self.go_api_keys()
            log(n, "api-keys", email, disp, "OK")

            mark(11, "new-key")
            mark(12, "key-name")
            mark(13, "create-key")
            mark(14, "api-key-value")
            key_name = f"key_api_{n}"
            api_key = self.create_api_key(key_name)
            log(n, "create-key", email, disp, "OK", key_name)
        except (AttemptFailed, SelectorMiss, ProxyDead, WebDriverException) as e:
            from .errors import AccountStranded
            raise AccountStranded(email, f"{type(e).__name__}: {str(e)[:200]}")
        return ("success", api_key, email)