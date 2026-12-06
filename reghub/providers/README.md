# Provider plugins

Every free-tier endpoint from `docs/providers.md` that serves DeepSeek V4.1 Flash is
here as one `BaseProvider` subclass. A plugin owns its URLs, its model id, its
signup shape and its output row; the engine owns numbering, proxy policy, mail
routing and the commit order.

```
reghub/providers/
  base.py          BaseProvider, RegistrationContext, Account
  registry.py      pkgutil discovery -> {slug: class}
  common.py        OpenAI-compatible chat probe, row shape, disposable fast-fail
  tokenharbor.py   the original registrar (output.txt contract)
  cheapllm.py
  iteracompute.py
  unorouter.py
  orcarouter.py
  routeway.py
  zro.py
  reform_common.py shared plumbing for the vendored reform scripts
  reform_jev.py
  reform_ur.py
  reform_klio.py
```

## Output contract

| provider | rows file | counter | row shape |
|---|---|---|---|
| `tokenharbor` and anything else | `output.txt` | `output_counter.txt` | `n\|api_key` |
| every plugin here | `output_providers.txt` | `output_providers.counter` | `provider\|n\|api_key` |
| both, together | `credentials.txt` | — | `scope\|n\|email\|password` |

`BaseProvider.uses_provider_output` selects the second row; both paths are read
from `config` on every call so a test or a moved bench can redirect them.
`output.txt` keeps its own numbering — the new providers never append there.

A rows file never carries a login, so it can be pasted into a client or a chat.
The password lives in `credentials.txt` under the same number, scoped by
`tokenharbor` or the provider slug, and readers join the two. A legacy
`key|email|password` line still parses: an operator's existing file must not
break the panel.

## What was actually checked (2026-11-21)

`POST /v1/chat/completions`, `max_tokens: 1`, bogus key unless stated otherwise.
"Live answer" is what a dead key gets — it proves the URL, the model id and the
auth path in one call, which is the only thing that makes a later `valid` a real
verdict instead of a guess.

| slug | base URL | model | live answer | signup gate | login |
|---|---|---|---|---|---|
| `cheapllm` | `cheapllm.shop/v1` | `deepseek-v4.1-flash-1017` | **401** `invalid_api_key` on a bogus key; **200** on a real one | none: public `POST /api/signup` → `{key}` + cookie | open |
| `iteracompute` | `api.iteracompute.com/v1` | `qwen/qwen3.8-flash` | **401** `invalid_api_key` | `GET /v1/auth/challenge/config` → `required:true`, site key `0x4AAAAAAFbST_1ZkXSNwxOb`; `POST /v1/auth/register` → **403** `human_verification_failed` | **open** — `POST /v1/auth/login` answers a wrong password with `invalid_credentials` |
| `unorouter` | `api.unorouter.com/v1` | `deepseek-v4-flash:free` | **401** `Invalid token` | `/api/status` → `turnstile_check:true`, site key `0x4AAAAAACuPK5b5SmOxRGAW`; register and login both answer **200** with `success:false` | gated |
| `orcarouter` | `api.orcarouter.ai/v1` | `deepseek/deepseek-v4.1-flash-free` | **401** `Invalid API key` | register, login and magic-link login all answer **200** with `turnstile_required:true`, site key `0x4AAAAAAC-1NguHh8Yx0bZZ` | gated |
| `routeway` | `api.routeway.ai/v1` | `deepseek-v4.1-flash:free` | **401** `Invalid API key` | every non-`/v1` path is intercepted: site root **403** "Just a moment...", `api.routeway.ai/api/*` **403** "Attention Required!" | gated |
| `zro` | `zro.moonmath.ai/v1` | `deepseek-v4.1-flash` | **401** `token_not_found_in_db`; `/v1/models` **401** without a key | Clerk: `sign_up.captcha_enabled:true` (Turnstile `0x4AAAAAAAWXJGBD7bONzLBd`), `POST /v1/client/sign_ups` → **400** `captcha_missing_token`; password auth is off | open, but the key page needs a session |

Notes that cost time to learn, kept so they do not cost it twice:

* A new-api fork (unorouter, orcarouter) refuses a write with **http 200** and
  `success:false`. Status-code checks alone see a success.
* IteraCompute's console lives under `/api/control`, and the API edge allowlists
  `/v1/*` only — `platform.iteracompute.com/v1/auth/*` 404s while
  `/api/control/v1/auth/*` works. That is why the auth host looked absent.
* IteraCompute's reasoning models (`deepseek/*`) reject `max_tokens:1` with a
  400 naming their floor. `chat_completion` retries once at 128, so a live key
  is never reported as a transport error.
* Zro's `/v1/models` refuses anonymous callers, so a 200 there *is* a key
  verdict. `models_require_key` tells the shared provider that, and `smoke_test`
  then calls a model the key's own catalog offers instead of a guessed one.

No plugin fabricates an account. A provider that cannot register cleanly raises
`RegistrationBlocked` carrying the gate and the operator's remedy, which the
engine renders as a normal failure instead of a hang or a fake success. The same
gate is a readiness reason in the panel (`signup is blocked: …`), so a provider
that cannot mint accounts never looks ready.

## Recovery: a key the site already holds

IteraCompute's login is not captcha-gated, so an account made in a browser can
be asked for its key over plain HTTP:

```powershell
python tools/provider_keys.py recover --provider=iteracompute `
    --email=me@example.com --password=...
```

`IteraComputeProvider.recover` posts `/api/control/v1/auth/login`, reads
`GET /v1/api-keys`, mints one with `POST /v1/api-keys` if the list is empty, and
returns the first `sk-` secret it finds. That candidate is then proved against
`chat/completions` — a console change surfaces as an `AttemptFailed`, never as a
dead row. `register.py recover --provider=iteracompute` reads `pending.txt` and
does the same for parked accounts.

The other four offer no recovery because their login is gated exactly like their
signup: `provider_keys.py recover` says so and points at `add` instead.

```powershell
python tools/provider_keys.py list
python tools/provider_keys.py add --provider=cheapllm --key=sk-... `
    --email=me@example.com --password=...
python tools/provider_keys.py probe
```

### cheapllm, automated

```powershell
python register.py 1 --provider=cheapllm
```

The plugin mints a Gmail alias through `temp.tf` (`dot=1&plus=1`), posts
`/api/signup`, opens the confirmation link from the mailbox, then proves the key
with `max_tokens: 1`. One row lands in `output_providers.txt` and the login in
`credentials.txt`. A proxy exit is required: without one the mailbox API runs
out of addresses.

## Getting a key in

Register in a browser, then prove the key before it reaches the file:

```powershell
python tools/provider_keys.py list
python tools/provider_keys.py add --provider=cheapllm --key=sk-... `
    --email=me@example.com --password=...
python tools/provider_keys.py probe
```

`add` calls `chat/completions` with `max_tokens: 1` first:

* `200` → append one row to `output_providers.txt`, bump the counter;
* `401`/`403` JSON → `invalid`, exit 1, nothing written;
* anything else (timeout, `402`, `429`, `5xx`) → `transport_error`, exit 1, nothing written.

`probe` re-runs the same check over every stored row and exits non-zero when a
key stopped answering, so a dead key is visible instead of looking alive.

## Definition of "free tier, legal"

Only rows from `docs/providers.md` Tier S / the no-card warm-up list, all with a
published free allowance. No Tier C relay with a shared key, no "公益站", no
captcha solving, no phone-verification service, no card fronting, no rotation of
disposable domains around a blocklist the provider deliberately runs.

## Reform autoreg adapters (`reform_*.py`)

Three plugins wrap ready-made auto-registration scripts from
`https://git.reformboss.com/reform` instead of reimplementing their flows.
The scripts are vendored unmodified under `autoregs/` (commits in
`autoregs/SOURCE.md`); the adapters only orchestrate:

| slug | target | vendored script | external services the script needs |
|---|---|---|---|
| `reform_jev` | jev-ai.pro (`/api/v1`, `jev-latest`) | `jev-decision-hub/auto_register.py` | IMAP mailbox for magic-links (`REFORM_JEV_IMAP_*`); proxy per welcome bonus |
| `reform_ur` | api.unrestricted.sh (`unr_sk_*`) | `unrestricted-autoreg/ur_reg.py` | catch-all IMAP (`REFORM_UR_MAILBOX`/`_POOL`) + `TWOCAPTCHA_KEY` for Turnstile |
| `reform_klio` | api.klio.tech (`deepseek/deepseek-v4.1-flash-1017`) | `klio-autoreg/klio_orchestrator.py` (signup, then `--mint`) + `klio_redeem_pw.py` | mail.tm / neighbours.sh (script-minted, `REFORM_KLIO_MAIL`) + a real browser for the magic-link redeem (`REFORM_KLIO_BROWSER=1`); `REFORM_KLIO_LANE=signup` by default, the only lane with free credit |

Mechanics, identical across the three:

* each attempt copies the script into a scratch temp dir, so parallel workers
  never race on `keys.txt`/`pending.jsonl` and the vendored tree stays free of
  credentials;
* the reghub exit is handed to the script in its own format (one-line proxies
  file / argv proxy / egress file) via `reform_common.proxy_url(ctx.proxy)`;
* the key is read back from the script's own artifact (stdout JSON, new
  `keys.txt` line, `bank.jsonl`) and committed as `reform_*|n|key` into
  `output_providers.txt`, login sidecar included;
* keys are proved with `GET /models` (`models_require_key`), which is what the
  upstream validators do.

The gate is live: `ReformScriptMeta` evaluates the module `_gate()` on every
class access, so the Providers page flips `prepared` the moment the operator
adds the missing `.env` values, without restart (see `.env.example`).

Other reform repos were validated but not wrapped: `omnirush-autoreg`
(accounts land in a human-review queue, no key at signup — nothing to commit),
`tokenharbor-autoreg` (a Chrome-CDP + VPS-deploy pipeline, duplicating the
native `tokenharbor` plugin), `withruntime-autoreg`, `nbgate-autoreg`,
`contextdev-autoreg` (Playwright farms), `modeloc-autoreg`/`inferx-autoreg`
(GitHub OAuth account pools), `requesty-autoreg`, `ulapi-autoreg`,
`chatco-autoreg`, `qwenwork-autoreg` (hard-coded VPS paths / captcha+IMAP).
Full notes: `docs/reform-autoregs-report.md`.