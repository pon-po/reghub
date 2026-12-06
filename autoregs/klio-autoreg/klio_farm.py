"""klio.tech autoreg — HTTP-only, server-action replay.
Stages: signup/auth action -> magic link (mail.tm poll) -> browser redeem -> session -> API key.
Usage: PY klio_farm.py --count N --emails file.txt --bank bank.jsonl
emails file: mail.tm accounts (self-registering, no IMAP needed)
"""
import json, urllib.request, urllib.error, time, sys, os, re, argparse, random, string, html
import klio_actions as ka

BASE = 'https://klio.tech'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0'

def action(url, aid, args, cookies=None):
    req = urllib.request.Request(url, data=json.dumps(args).encode(), method='POST', headers={
        'Accept':'text/x-component','Content-Type':'text/plain;charset=UTF-8','Next-Action':aid,
        'Next-Url':url,'Origin':BASE,'Referer':url,'User-Agent':UA,
        **({'Cookie':cookies} if cookies else {})})
    try:
        r=urllib.request.urlopen(req,timeout=30)
        return r.status, r.read().decode('utf-8','replace'), dict(r.headers)
    except urllib.error.HTTPError as e: return e.code, e.read().decode('utf-8','replace'), dict(e.headers)
    except Exception as e: return 0, str(e), {}

def signup(email, name, org):
    st,out,h = action(f'{BASE}/signup', ka.aid('signup'), [{'email':email,'name':name,'organizationName':org,'returnTo':None}])
    return st==200 and '"success":true' in out, out

def magiclink(email):
    st,out,h = action(f'{BASE}/auth', ka.aid('auth'), [email,None])
    return st==200 and '"success":true' in out, out

def mailtm_acct():
    import urllib.request as R
    dom=json.load(R.urlopen('https://api.mail.tm/domains',timeout=15))['hydra:member'][0]['domain']
    a='kl'+rnd(9)+'@'+dom;p='X'+''.join(random.choice(string.ascii_letters+string.digits) for _ in range(10))
    def _p(u,d):
        r=R.Request(u,data=json.dumps(d).encode(),method='POST',headers={'Content-Type':'application/json'})
        return json.load(R.urlopen(r,timeout=20))
    _p('https://api.mail.tm/accounts',{'address':a,'password':p})
    return a,p,_p('https://api.mail.tm/token',{'address':a,'password':p})['token']

def poll_link(tok,timeout=240):
    import urllib.request as R
    t0=time.time()
    while time.time()-t0<timeout:
        try:
            ms=json.load(R.urlopen(R.Request('https://api.mail.tm/messages',headers={'Authorization':'Bearer '+tok}),timeout=15))['hydra:member']
            if ms:
                m=json.load(R.urlopen(R.Request('https://api.mail.tm/messages/'+ms[0]['id'],headers={'Authorization':'Bearer '+tok}),timeout=15))
                l=re.search(r'https?://klio\.tech/api/identity/magic-link/verify[^\s<"\']+',html.unescape(m.get('text') or (m.get('html') or [''])[0]))
                if l: return l.group(0)
        except Exception: pass
        time.sleep(6)
    return None

def rnd(n=6): return ''.join(random.choice(string.ascii_lowercase) for _ in range(n))

def run(count, bank_path):
    bank = open(bank_path,'a',encoding='utf-8') if bank_path else None
    done=0
    for i in range(count):
        try:
            email,pw,tok=mailtm_acct()
            ok,out = signup(email,'N R','Lab'+rnd(4))
            if not ok:
                ok,out = magiclink(email)  # auth-фолбэк создаёт акк при первом логине
            print(f'[{i}] {email} signup={ok}', flush=True)
            if not ok:
                print('  ', out[60:200]); time.sleep(20); continue
            link = poll_link(tok,240)
            print(f'[{i}] link: {bool(link)}', flush=True)
            if link:
                if bank:
                    bank.write(json.dumps({'email':email,'pw':pw,'link':link,'ts':time.time()})+'\\n'); bank.flush()
                done+=1
            time.sleep(3)
        except Exception as e:
            print(f'[{i}] ERR {e}', flush=True); time.sleep(8)
    print('DONE', done)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--count',type=int,default=3)
    ap.add_argument('--bank',default='bank.jsonl')
    a=ap.parse_args()
    run(a.count,a.bank)
