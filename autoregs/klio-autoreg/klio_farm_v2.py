"""klio.tech farm v2 — signup (mail.tm) + browser redeem via hermes browser harness.
Runs N accounts: signup->mail.tm->magic link->(browser redeem by caller)->workspace->key.
This script does the HTTP part + prints links to links.txt for browser redeem.
"""
import json, urllib.request, time, random, string, re, sys, os, html
import klio_actions as ka

BASE='https://klio.tech'
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0'

def post(u,d,h={}):
    r=urllib.request.Request(u,data=json.dumps(d).encode(),method='POST',headers={'Content-Type':'application/json','Accept':'application/json',**h})
    return json.load(urllib.request.urlopen(r,timeout=30))

def action(url,aid,args):
    req=urllib.request.Request(url,data=json.dumps(args).encode(),method='POST',headers={
        'Accept':'text/x-component','Content-Type':'text/plain;charset=UTF-8','Next-Action':aid,
        'Origin':BASE,'Referer':url,'User-Agent':UA})
    try:
        return urllib.request.urlopen(req,timeout=30).read().decode('utf-8','replace')
    except urllib.error.HTTPError as e: return e.read().decode('utf-8','replace')
    except Exception as e: return str(e)

def rnd(n=8): return ''.join(random.choice(string.ascii_lowercase) for _ in range(n))

def mailtm_acct():
    dom=json.load(urllib.request.urlopen('https://api.mail.tm/domains',timeout=15))['hydra:member'][0]['domain']
    addr='kl'+rnd(9)+'@'+dom; pw='Xq'+''.join(random.choice(string.ascii_letters+string.digits) for _ in range(10))
    post('https://api.mail.tm/accounts',{'address':addr,'password':pw})
    tok=post('https://api.mail.tm/token',{'address':addr,'password':pw})['token']
    return addr,pw,tok

def wait_link(tok,timeout=150):
    t0=time.time()
    while time.time()-t0<timeout:
        try:
            msgs=json.load(urllib.request.urlopen(urllib.request.Request('https://api.mail.tm/messages',headers={'Authorization':'Bearer '+tok}),timeout=15))['hydra:member']
            if msgs:
                m=json.load(urllib.request.urlopen(urllib.request.Request('https://api.mail.tm/messages/'+msgs[0]['id'],headers={'Authorization':'Bearer '+tok}),timeout=15))
                body=html.unescape(m.get('text') or (m.get('html') or [''])[0])
                l=re.search(r'https?://klio\.tech/api/identity/magic-link/verify[^\s<"\']+',body)
                if l: return l.group(0)
        except Exception: pass
        time.sleep(6)
    return None

def run(n,links_file,bank_file):
    links=open(links_file,'a'); bank=open(bank_file,'a')
    for i in range(n):
        try:
            addr,pw,tok=mailtm_acct()
            out=action(BASE+'/signup',ka.aid('signup'),[{'email':addr,'name':'N R','organizationName':'L'+rnd(4),'returnTo':None}])
            ok='"success":true' in out
            print(f'[{i}] {addr} signup={ok}',flush=True)
            if not ok: print('  ',out[60:160]); time.sleep(20); continue
            link=wait_link(tok)
            print('   link:',bool(link),flush=True)
            if link:
                links.write(link+'\n'); links.flush()
                bank.write(json.dumps({'email':addr,'pw':pw,'token':tok,'link':link})+'\n'); bank.flush()
            time.sleep(3)
        except Exception as e:
            print(f'[{i}] ERR {e}',flush=True); time.sleep(10)
    links.close(); bank.close()

if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser(description='klio farm v2: signup + collect links (HTTP part only).')
    ap.add_argument('--count', type=int, default=5, help='accounts to attempt (default 5)')
    ap.add_argument('--links', default='links.txt', help='links output file (default links.txt)')
    ap.add_argument('--bank', default='bank.jsonl', help='bank output file (default bank.jsonl)')
    a=ap.parse_args()
    run(a.count, a.links, a.bank)
