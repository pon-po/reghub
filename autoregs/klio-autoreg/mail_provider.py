"""mail_provider — pluggable email backends for klio-autoreg.

Each provider exposes: create() -> (address, password, handle), and
wait_link(handle, regex, timeout) -> url or None.
Pick one via env MAIL_PROVIDER or function arg.

Providers:
  mailtm      — api.mail.tm REST (default)
  neighbours  — neighbours.sh keyless JSON (zero-token, no account step)
  secmail     — 1secmail.com/api genRandomMailbox
  guerrilla   — guerrillamail.com JSON API
  tonline     — t-online.de IMAP (needs pool file + IMAP-capable egress)
  gmail       — gmail IMAP via app-password (env GMAIL_DONORS=/path/donors.json)
"""
import json, urllib.request, urllib.error, time, random, string, re, os, imaplib, ssl, html

UA='Mozilla/5.0'

def _j(u,data=None,method=None,hdr=None,tmo=20,retries=3):
    """JSON request. Retries 429/5xx with backoff (mail.tm throttles hard)."""
    h={'Accept':'application/json','User-Agent':UA,**(hdr or {})}
    if data is not None: h['Content-Type']='application/json'
    attempt=0
    while True:
        r=urllib.request.Request(u,data=json.dumps(data).encode() if data is not None else None,
            method=method or ('POST' if data is not None else 'GET'),headers=h)
        try:
            return json.load(urllib.request.urlopen(r,timeout=tmo))
        except urllib.error.HTTPError as e:
            if e.code in (429,500,502,503,504) and attempt<retries:
                time.sleep((5,15,30)[min(attempt,2)]); attempt+=1; continue
            raise

def _items(d):
    """mail.tm answers hydra JSON-LD or a bare list depending on Accept."""
    if isinstance(d,dict) and 'hydra:member' in d: return d['hydra:member']
    return d if isinstance(d,list) else []

def _link(body):
    """Extract the magic link; unescape entities and soft-wrapped HTML."""
    l=LINK_RE.search(html.unescape(body or '').replace('=\r\n','').replace('=\n',''))
    return l.group(0) if l else None

def _rnd(n=8): return ''.join(random.choice(string.ascii_lowercase) for _ in range(n))
def _pw(n=10): return 'X'+''.join(random.choice(string.ascii_letters+string.digits) for _ in range(n))

LINK_RE=re.compile(r'https?://klio\.tech/api/identity/magic-link/verify[^\s<"\']+')


# ---------- mail.tm ----------

_MT_DOMAIN=None
def _mt_domain():
    global _MT_DOMAIN
    if not _MT_DOMAIN:
        _MT_DOMAIN=_items(_j('https://api.mail.tm/domains',tmo=15))[0]['domain']
    return _MT_DOMAIN

def mailtm_create():
    dom=_mt_domain()
    a='kl'+_rnd(9)+'@'+dom; p=_pw()
    _j('https://api.mail.tm/accounts',{'address':a,'password':p})
    tok=_j('https://api.mail.tm/token',{'address':a,'password':p})['token']
    return {'provider':'mailtm','addr':a,'pw':p,'tok':tok}

def mailtm_wait(h,tmo=240):
    t0=time.time()
    while time.time()-t0<tmo:
        try:
            ms=_items(_j('https://api.mail.tm/messages',hdr={'Authorization':'Bearer '+h['tok']},tmo=15))
            if ms:
                m=_j('https://api.mail.tm/messages/'+ms[0]['id'],hdr={'Authorization':'Bearer '+h['tok']},tmo=15)
                l=_link(m.get('text') or (m.get('html') or [''])[0])
                if l: return l
        except Exception: pass
        time.sleep(5)
    return None


# ---------- neighbours.sh (keyless, zero-token) ----------

# Domains that register fine but never get the $5 signup credit -> keys die with
# 402 insufficient_credit. Verified twice (kloiovumudb, klkpmkeuoay @tp.hcap.ai).
NO_CREDIT_DOMAINS = {'tp.hcap.ai'}


def nb_create():
    d=_j('https://neighbours.sh/api/v1/config/domains',tmo=15)
    base=d.get('data',d) if isinstance(d,dict) else d
    doms=base.get('domains') if isinstance(base,dict) else base
    # 19 domains — spread accounts over them instead of hammering one, and skip
    # the joke-length ones that can trip address validation.
    doms=[(x.get('domain') or x.get('name')) if isinstance(x,dict) else x for x in (doms or [])]
    doms=[x for x in doms if isinstance(x,str) and len(x)<=30]   # skip joke-length TLDs
    doms=[x for x in doms if x not in NO_CREDIT_DOMAINS]         # no-credit domains
    dom=random.choice(doms) if doms else ''
    a='kl'+_rnd(9)+'@'+dom
    return {'provider':'neighbours','addr':a,'pw':None}

def nb_wait(h,tmo=240):
    t0=time.time()
    while time.time()-t0<tmo:
        try:
            d=_j(f"https://neighbours.sh/api/v1/inbox/{h['addr']}",tmo=15)
            d=d.get('data',d) if isinstance(d,dict) else d
            msgs=(d.get('messages') or d.get('emails') or d) if isinstance(d,dict) else d
            for m in msgs if isinstance(msgs,list) else []:
                uid=m.get('uid') or m.get('id')
                if not uid: continue
                full=_j(f"https://neighbours.sh/api/v1/inbox/{h['addr']}/{uid}",tmo=15)
                full=full.get('data',full) if isinstance(full,dict) else full
                body=full.get('text') or full.get('body') or (full.get('html') or '')
                l=_link(body)
                if l: return l
        except Exception: pass
        time.sleep(5)
    return None


# ---------- 1secmail ----------

SM_BASE=os.environ.get('SECMAIL_BASE','https://www.1secmail.com')
# NOTE: 1secmail is effectively dead (HTTPS cert mismatch, HTTP 404) — kept as opt-in only.

def sm_create():
    r=_j(SM_BASE+'/api/v1/?action=genRandomMailbox&count=1',tmo=15)
    a=r[0]; user,dom=a.split('@')
    return {'provider':'secmail','addr':a,'user':user,'dom':dom}

def sm_wait(h,tmo=240):
    t0=time.time()
    while time.time()-t0<tmo:
        try:
            ms=_j(f"{SM_BASE}/api/v1/?action=getMessages&login={h['user']}&domain={h['dom']}",tmo=15)
            for m in ms:
                full=_j(f"{SM_BASE}/api/v1/?action=readMessage&login={h['user']}&domain={h['dom']}&id={m['id']}",tmo=15)
                l=_link(full.get('body') or '')
                if l: return l
        except Exception: pass
        time.sleep(5)
    return None


# ---------- guerrillamail ----------

def gm_create():
    sid=None
    r=urllib.request.Request('https://api.guerrillamail.com/ajax.php?f=set_email_user&email_user=kl'+_rnd(8)+'&lang=en',
        headers={'User-Agent':UA})
    resp=urllib.request.urlopen(r,timeout=20)
    d=json.load(resp)
    for c in resp.headers.get_all('Set-Cookie') or []:
        if 'PHPSESSID' in c: sid=c.split(';')[0].split('=')[1]
    return {'provider':'guerrilla','addr':d['email_addr'],'sid':sid,'seq':0}

def gm_wait(h,tmo=240):
    t0=time.time()
    while time.time()-t0<tmo:
        try:
            r=urllib.request.Request(f"https://api.guerrillamail.com/ajax.php?f=get_email_list&offset=0&seq={h['seq']}&sid_token={h['sid']}",
                headers={'User-Agent':UA})
            d=json.load(urllib.request.urlopen(r,timeout=15))
            for m in d.get('list',[]):
                r2=urllib.request.Request(f"https://api.guerrillamail.com/ajax.php?f=fetch_email&email_id={m['mail_id']}&sid_token={h['sid']}",
                    headers={'User-Agent':UA})
                e=json.load(urllib.request.urlopen(r2,timeout=15))
                l=_link((e.get('mail_body') or '')+(e.get('mail_excerpt') or ''))
                if l: return l
            h['seq']=d.get('seq',h['seq'])
        except Exception: pass
        time.sleep(6)
    return None


# ---------- t-online IMAP (pool) ----------

def ton_create(pool_path):
    """pool_path = file of email:password lines."""
    import random as R
    lines=[l.strip() for l in open(pool_path) if ':' in l]
    if not lines: raise RuntimeError('empty pool')
    line=R.choice(lines)
    a,p=line.split(':',1)
    return {'provider':'tonline','addr':a,'pw':p,'imap_host':'secureimap.t-online.de','imap_port':993}

def ton_wait(h,tmo=240):
    t0=time.time(); base_uid=None
    while time.time()-t0<tmo:
        try:
            ctx=ssl.create_default_context()
            m=imaplib.IMAP4_SSL(h['imap_host'],h['imap_port'],ssl_context=ctx)
            m.login(h['addr'],h['pw']); m.select('INBOX')
            typ,ids=m.search(None,'FROM','klio')
            if typ=='OK' and ids[0]:
                uid=ids[0].split()[-1]
                if base_uid is None: base_uid=uid
                elif uid==base_uid: m.logout(); time.sleep(6); continue
                _,f=m.fetch(uid,'(RFC822)')
                body=f[0][1].decode(errors='replace')
                l=_link(body)
                if l:
                    m.logout(); return l
            m.logout()
        except Exception: pass
        time.sleep(8)
    return None


# ---------- registry ----------
# NOTE: gmail снят из списка — dedup по реальному ящику даёт $0 credit на klio,
# даже на +alias. Реальный акк gmail нужен только для OAuth-лейнов, не для чтения писем.

PROVIDERS={
    'mailtm':    (mailtm_create, mailtm_wait),
    'neighbours':(nb_create,     nb_wait),
    'secmail':   (sm_create,     sm_wait),
    'guerrilla': (gm_create,     gm_wait),
    'tonline':   (ton_create,    ton_wait),
}

def create(provider='mailtm', **kw):
    """Create a fresh mailbox. Returns handle dict."""
    fn,_=PROVIDERS[provider]
    if provider=='tonline':
        return fn(kw.get('pool') or os.environ.get('TONLINE_POOL','working_mails.txt'))
    return fn()

def wait_link(handle,tmo=240):
    """Poll mailbox until magic link found."""
    _,fn=PROVIDERS[handle['provider']]
    return fn(handle,tmo)

if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser(description='Create a disposable mailbox and optionally wait for the klio magic link.')
    ap.add_argument('provider', nargs='?', default='mailtm', choices=sorted(PROVIDERS))
    ap.add_argument('--pool', default=None, help='email:password file for tonline (env TONLINE_POOL)')
    ap.add_argument('--wait', action='store_true', help='poll until the magic link arrives')
    ap.add_argument('--timeout', type=int, default=240, help='link wait timeout, seconds (default 240)')
    a=ap.parse_args()
    h=create(a.provider, pool=a.pool)
    print('created:',h,flush=True)
    if a.wait:
        print('link:', wait_link(h,a.timeout),flush=True)
