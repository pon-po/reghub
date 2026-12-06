import requests, sys

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
      'Accept': 'application/json', 'Content-Type': 'application/json'}


def probe(name, method, url, **kw):
    try:
        r = requests.request(method, url, timeout=15, headers=UA, **kw)
        print(f"{name}: {r.status_code} {r.text[:180]!r}")
    except Exception as e:
        print(f"{name}: ERR {type(e).__name__} {str(e)[:110]}")


probe("mail.tm domains", "GET", "https://api.mail.tm/domains?page=1")
probe("mail.gw domains", "GET", "https://api.mail.gw/domains?page=1")
probe("inboxkitten new", "GET", "https://api.inboxkitten.com/api/v1/temp/new")
probe("dropmail", "POST", "https://dropmail.me/api/graphql/web-test-20250101",
      json={"query": "mutation{introduceSession{id,expiresAt,addresses{address}}}"})
probe("1secmail", "GET",
      "https://www.1secmail.com/api/v1/?action=genRandomMailbox&count=1")
probe("temp.lol create", "POST", "https://api.tempmail.lol/v2/inbox/create", json={})