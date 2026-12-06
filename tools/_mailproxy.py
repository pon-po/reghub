import requests, sys, time

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
      'Accept': 'application/json', 'Content-Type': 'application/json'}

proxies = [l.strip() for l in open("good_proxies.txt", encoding="utf-8") if l.strip()][:5]
for p in proxies:
    url = "socks5h://" + p
    px = {"http": url, "https": url}
    try:
        r = requests.post("https://api.tempmail.lol/v2/inbox/create", json={},
                          timeout=25, headers=UA, proxies=px)
        txt = r.text.replace("\n", " ")[:110]
        print(f"{p}: {r.status_code} {txt}")
        if r.status_code in (200, 201):
            d = r.json()
            print("   ->", d.get("address"))
    except Exception as e:
        print(f"{p}: ERR {type(e).__name__} {str(e)[:90]}")
    time.sleep(1)