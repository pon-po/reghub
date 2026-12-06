"""Step 1+2: signup via mail.tm -> output pending links (need browser redeem)."""
import json, urllib.request, time, random, string, re, sys, os, html
import klio_actions as ka

BASE='https://klio.tech'; UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0'

def post(u,d,h={}):
    r=urllib.request.Request(u,data=json.dumps(d).encode(),method='POST',headers={'Content-Type':'application/json','Accept':'application/json',**h})
    return json.load(urllib.request.urlopen(r,timeout=30))
def rnd(n=8): return ''.join(random.choice(string.ascii_lowercase) for _ in range(n))
def mailtm():
    dom=json.load(urllib.request.urlopen('https://api.mail.tm/domains',timeout=15))['hydra:member'][0]['domain']
    a='kl'+rnd(9)+'@'+dom; p='Xq'+''.join(random.choice(string.ascii_letters+string.digits) for _ in range(10))
    post('https://api.mail.tm/accounts',{'address':a,'password':p})
    return a,p,post('https://api.mail.tm/token',{'address':a,'password':p})['token']
def waitlink(tok,tmo=140):
    t0=time.time()
    while time.time()-t0<tmo:
        try:
            ms=json.load(urllib.request.urlopen(urllib.request.Request('https://api.mail.tm/messages',headers={'Authorization':'Bearer '+tok}),timeout=15))['hydra:member']
            if ms:
                m=json.load(urllib.request.urlopen(urllib.request.Request('https://api.mail.tm/messages/'+ms[0]['id'],headers={'Authorization':'Bearer '+tok}),timeout=15))
                l=re.search(r'https?://klio\.tech/api/identity/magic-link/verify[^\s<"\']+', html.unescape(m.get('text') or (m.get('html') or [''])[0]))
                if l: return l.group(0)
        except Exception: pass
        time.sleep(5)
def run(n, queue='pending.jsonl'):
    q=open(queue,'a')
    for i in range(n):
        try:
            a,p,tok=mailtm()
            req=urllib.request.Request(BASE+'/signup',data=json.dumps([{'email':a,'name':'N R','organizationName':'L'+rnd(4),'returnTo':None}]).encode(),method='POST',headers={'Accept':'text/x-component','Content-Type':'text/plain;charset=UTF-8','Next-Action':ka.aid('signup'),'Origin':BASE,'Referer':BASE+'/signup','User-Agent':UA})
            out=urllib.request.urlopen(req,timeout=30).read().decode('utf-8','replace')
            ok='"success":true' in out
            print(f'[{i}] {a} signup={ok}',flush=True)
            if not ok: time.sleep(15); continue
            link=waitlink(tok)
            print(f'   link={bool(link)}',flush=True)
            if link:
                q.write(json.dumps({'email':a,'pw':p,'link':link,'ws':'L'+rnd(4)})+'\n'); q.flush()
            time.sleep(2)
        except Exception as e:
            print(f'[{i}] ERR {e}',flush=True); time.sleep(8)
    q.close()
if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser(description='klio signup via mail.tm -> pending links (browser redeem needed).')
    ap.add_argument('--count', type=int, default=5, help='accounts to attempt (default 5)')
    ap.add_argument('--queue', default='pending.jsonl', help='output queue (default pending.jsonl)')
    a=ap.parse_args()
    run(a.count, a.queue)
