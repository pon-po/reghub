#!/usr/bin/env python3
"""ur_reg.py — регистрация аккаунта на unrestricted.sh по HTTP (без браузера).

Флоу:
    Turnstile (2captcha) -> POST /api/auth/sign-in/magic-link (x-captcha-response)
    -> письмо magic-link (IMAP) -> GET ссылки (cookie сессии)
    -> GET /api/wallet (balanceMicrocents, welcomeWithheld)
    -> POST /keys (Next-Action) -> unr_sk_...

usage:
    python ur_reg.py "email@domain:imap_password" [proxy|direct]

Прокси: http://user:pass@host:port либо socks5://host:port.
Печать: одна JSON-строка с результатом.

ENV:
    TWOCAPTCHA_KEY      ключ 2captcha (обязателен)
    UR_MAIL_HOST        ssh-хост с mail_reader.py (по умолчанию пусто = читать локально)
    UR_MAIL_PATH        путь к mail_reader.py на хосте (по умолчанию /root/mail_reader.py)
    UR_SSH_KEY          приватный ключ для ssh (по умолчанию ~/.ssh/id_ed25519)
    UR_NEXT_ACTION      Next-Action хэш эндпоинта /keys (меняется при деплое сервиса)
    UR_MAIL_WAIT        сколько секунд ждать письмо (по умолчанию 120)
"""
import json
import os
import re
import secrets
import subprocess
import sys
import time

import requests

BASE = "https://unrestricted.sh"
SITEKEY = "0x4AAAAAAE0Ejmo0NV9mf20B"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36")
NEXT_ACTION = os.environ.get("UR_NEXT_ACTION", "60761de63c00065c1e86debf70258e1671b2173da1")
CAPKEY = os.environ.get("TWOCAPTCHA_KEY", "").strip()
MAIL_HOST = os.environ.get("UR_MAIL_HOST", "").strip()
MAIL_PATH = os.environ.get("UR_MAIL_PATH", "/root/mail_reader.py")
SSH_KEY = os.environ.get("UR_SSH_KEY", os.path.expanduser("~/.ssh/id_ed25519"))
MAIL_WAIT = int(os.environ.get("UR_MAIL_WAIT", "120"))


def solve(pageurl):
    """Turnstile через 2captcha. Пустая строка = не решено."""
    if not CAPKEY:
        return ""
    try:
        j = requests.post("https://2captcha.com/in.php",
                          data={"key": CAPKEY, "method": "turnstile", "sitekey": SITEKEY,
                                "pageurl": pageurl, "useragent": UA, "json": 1},
                          timeout=40).json()
    except Exception:
        return ""
    if j.get("status") != 1:
        return ""
    rid = j["request"]
    for _ in range(40):
        time.sleep(5)
        try:
            r = requests.get("https://2captcha.com/res.php",
                             params={"key": CAPKEY, "action": "get", "id": rid, "json": 1},
                             timeout=30).json()
        except Exception:
            continue
        if r.get("status") == 1:
            return r["request"]
        if r.get("request") != "CAPCHA_NOT_READY":
            return ""
    return ""


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def wait_link(addr, pw, min_ts, timeout=None):
    """Ищет ссылку в почте: локально либо через mail_reader.py по ssh."""
    timeout = timeout or MAIL_WAIT
    args = "%s %s %d %d unrestricted.sh" % (_q(addr), _q(pw), min_ts, timeout)
    if MAIL_HOST:
        cmd = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=20",
               "-i", SSH_KEY, MAIL_HOST, "python3 %s %s" % (MAIL_PATH, args)]
    else:
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            "mail_reader.py")] + \
              [addr, pw, str(min_ts), str(timeout), "unrestricted.sh"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 120)
        for line in (r.stdout or "").splitlines():
            if line.startswith("https://"):
                return line.strip()
    except Exception:
        return None
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    cred = sys.argv[1]
    proxy = sys.argv[2] if len(sys.argv) > 2 else "direct"
    addr, pw = cred.split(":", 1)
    rec = {"email": addr, "domain": addr.split("@")[-1].lower(), "proxy": proxy}
    t0 = int(time.time()) - 60

    s = requests.Session()
    s.headers["user-agent"] = UA
    if proxy != "direct":
        s.proxies = {"http": proxy, "https": proxy}

    tok = solve(BASE + "/signup")
    rec["captcha_len"] = len(tok)
    if not tok:
        rec["result"] = "captcha_fail"
        print(json.dumps(rec, ensure_ascii=False))
        return

    headers = {"content-type": "application/json", "origin": BASE,
               "referer": BASE + "/signup", "x-captcha-response": tok,
               "x-signup-device": secrets.token_hex(16),
               "x-signup-context": "%7B%22landingPath%22%3A%22%2Fsignup%22%7D",
               "x-signup-automation": "none"}
    body = {"email": addr, "callbackURL": "/dashboard",
            "newUserCallbackURL": "/dashboard", "errorCallbackURL": "/auth/error"}
    try:
        r = s.post(BASE + "/api/auth/sign-in/magic-link", json=body, headers=headers, timeout=45)
    except Exception as e:
        rec["result"] = "err:" + type(e).__name__
        print(json.dumps(rec, ensure_ascii=False))
        return
    rec["magiclink"] = [r.status_code, r.text[:120]]
    if r.status_code == 429:
        rec["result"] = "rate_limited"
        print(json.dumps(rec, ensure_ascii=False))
        return
    if r.status_code != 200:
        low = r.text.lower()
        rec["result"] = "domain_blocked" if ("domain" in low or "disposable" in low) else "magiclink_fail"
        print(json.dumps(rec, ensure_ascii=False))
        return

    link = wait_link(addr, pw, t0)
    rec["link"] = bool(link)
    if not link:
        rec["result"] = "no_mail"
        print(json.dumps(rec, ensure_ascii=False))
        return

    v = None
    last = ""
    for _ in range(3):
        try:
            v = s.get(link, timeout=45, allow_redirects=True)
            break
        except Exception as e:
            last = type(e).__name__
            time.sleep(3)
    if v is None:
        rec["result"] = "verify_err:" + last
        print(json.dumps(rec, ensure_ascii=False))
        return
    rec["final"] = v.url[:90]
    if "/auth/error" in v.url:
        rec["result"] = "verify_error"
        print(json.dumps(rec, ensure_ascii=False))
        return

    try:
        w = s.get(BASE + "/api/wallet", headers={"referer": BASE + "/dashboard"}, timeout=30).json()
    except Exception:
        w = {}
    rec["balance"] = (w.get("balanceMicrocents") or 0) / 1e8
    rec["withheld"] = w.get("welcomeWithheld")

    h3 = {"content-type": "text/plain;charset=UTF-8", "accept": "text/x-component",
          "next-action": NEXT_ACTION, "origin": BASE, "referer": BASE + "/dashboard"}
    try:
        k = s.post(BASE + "/keys", data=json.dumps(["First key", "home"]), headers=h3, timeout=45)
        m = re.search(r"unr_sk_[a-z0-9]+", k.text)
        rec["key"] = m.group(0) if m else ""
        rec["keys_status"] = k.status_code
    except Exception as e:
        rec["key"] = ""
        rec["keys_err"] = type(e).__name__
    rec["result"] = "credit" if rec["balance"] > 0 else "no_credit"
    print(json.dumps(rec, ensure_ascii=False))


if __name__ == "__main__":
    main()