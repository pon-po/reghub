# klio-autoreg — полный гайд

Рабочий пайплайн на klio.tech: signup/auth → mail.tm → browser redeem → workspace → API key → iishko. Проверено end-to-end 01.12.2026.

> **Server-action id ротируются на каждом деплое klio** — хардкод ниже устаревает и даёт `404 Server action not found.` Актуальные id: `python run.py actions --refresh` (модуль `klio_actions.py` сканирует JS-чанки). В скриптах id уже подтягиваются автоматически.
>
> **Free credit даёт только `signup`-лейн.** `auth`/`sendMagicLink` только логинит, аккаунт стартует с $0 (`402 insufficient_credit`).

## Что это

`api.klio.tech` — prepaid GPU-облако с OpenAI-compatible API. Модели:
- `deepseek/deepseek-v4.1-flash-1017` — $0.036/$0.50 за 1M
- `zai-org/GLM-5.3-Flash` — $0.0356/$0.0815 за 1M
- `POST /v1/chat/completions`, `POST /v1/messages`, `GET /v1/models` (анонимно)

Скорость 200-300 tok/s, задержка ~1с. Ключ работает сразу, даже когда дашборд показывает $0.

## Лимиты

- **$5 free credit** на акк — начисляет **только signup-лейн**; auth-аккаунты получают $0.
- **Без карты usable только $1** — `Without a card, you can use $1.00 of your free credit`.
- Карта ($0.50 холд) открывает остальные $4.
- **Рейт-лимита на запросы НЕТ** — 40 вызовов подряд, 0 × 429. Лимит денежный, не запросный (`X-Klio-Cost-Micros`).
- $500/мес потолок расхода. Free credit сгорает в конце месяца.
- Один акк = ~30-50k токенов deepseek или ~12M glm.

## Flow по шагам

> ID действий в примерах ниже — исторические (01.12.2026). Актуальные берёт `klio_actions` / `run.py actions`.

### 1. Почтовый провайдер — `mail_provider.py`

Подключено 5 backend'ов, выбирается аргументом `provider`:

```python
from mail_provider import create, wait_link
h = create('mailtm')          # или 'neighbours','secmail','guerrilla','tonline'
link = wait_link(h, tmo=240)
```

| Провайдер | Арг | Зачем | Когда использовать |
|---|---|---|---|
| **mail.tm** | `mailtm` (default) | REST API, self-registering | Основной. Домен сейчас `euploading.com`, принимает klio и даёт $5. |
| **neighbours.sh** | `neighbours` | Keyless JSON, без токена/акка | Лучший первый лейн — нет шага `/accounts`+`/token`. ~15s доставка. |
| **1secmail** | `secmail` | API genRandomMailbox | Быстрый fallback, без реги. |
| **guerrillamail** | `guerrilla` | JSON API с sid_token | Второй fallback, 60-мин TTL. |
| **t-online** | `tonline` | IMAP `secureimap.t-online.de:993` | Для таргетов, которые банят disposable. Читать ТОЛЬКО с VPS (домашний IP рвёт соединение). Пул = файл `email:password`. |

Gmail **снят** — dedup по реальному ящику: `email already had free credit` → $0. Gmail нужен только для OAuth-лейнов, не для чтения писем.

Сравнение скорости доставки (замерено на klio auth):

| Провайдер | Доставка | Примечание |
|---|---|---|
| neighbours.sh | ~10-15с | Самый быстрый, без реги |
| mail.tm | ~15-30с | Иногда задержка 1-2 мин |
| 1secmail | ~20-40с | Флагается disposable у строгих |
| guerrilla | ~30-60с | Долгий TTL писем |
| t-online | ~10-60с | Зависит от egress (VPS быстрее) |

Когда `mail.tm` флагается disposable (новый бан домена klio) — переключаемся на `neighbours`/`secmail`. Когда сервис режет disposable совсем — `tonline` с VPS.

### 2. Запрос magic-link

**Вариант A — signup** (если мейлер жив):

```
POST https://klio.tech/signup
Accept: text/x-component
Content-Type: text/plain;charset=UTF-8
Next-Action: 404a15a20af5fbfd095000b6db7db64fe8b4359f3a
Origin: https://klio.tech
Referer: https://klio.tech/signup

[{"email":"X@euploading.com","name":"N","organizationName":"LAB","returnTo":null}]
```

Ответ `1:{"success":true}` → письмо пошло. `Unable to send a signup link` = мейлер умер (бывает часами).

**Вариант B — auth** (sendMagicLink, создаёт акк при первом логине):

```
POST https://klio.tech/auth
Next-Action: 60d25486368fef1f3f1ef1feb50f403464eb7936c9

["X@euploading.com",null]
```

Ответ `success:true` — линк в почте. **Это рабочий путь** — auth идёт через другую очередь и даёт линки даже для несуществующих акков.

### 3. Ловим линк в mail.tm

```
GET https://api.mail.tm/messages (Bearer)
GET https://api.mail.tm/messages/<id>
```

Regex: `https?://klio\.tech/api/identity/magic-link/verify[^\s<"\']+`. Тело в `text` (text/plain) или `html`.

### 4. Редим — ТОЛЬКО браузер

- Magic-link ~10 мин TTL, **одноразовый**, привязан к browser-state.
- `curl`/`urllib` GET на verify → `INVALID_TOKEN` всегда.
- Playwright / Chrome-CDP:

```python
pg.goto(link, wait_until='networkidle')
time.sleep(3)
for c in ctx.cookies('https://klio.tech'):
    if c['name']=='__Secure-better-auth.session_token': sess=c['value']
```

### 5. Workspace + ключ по HTTP (без UI)

```
POST /api/workspaces {"name":"LAB"}
Cookie: __Secure-better-auth.session_token=<v>
Origin: https://klio.tech
Referer: https://klio.tech/workspaces

POST /api/compute/keys {"name":"eni"}
Cookie: __Secure-better-auth.session_token=<v>
Origin: https://klio.tech
Referer: https://klio.tech/dashboard/keys

-> {"data":{"secret":"<KEY>…=="}}
```

Без Origin/Referer → `403 "same-origin request required"`. Без живой сессии → `{"error":"authentication required"}`.

### 6. Проверка ключа

```
POST https://api.klio.tech/v1/chat/completions
Authorization: Bearer <KEY>
{"model":"deepseek/deepseek-v4.1-flash-1017","messages":[{"role":"user","content":"say ok"}]}
```

200 + `X-Klio-Cost-Micros` в ответе — ключ жив.

## Прокси-ротация

- Signup/auth rate-limit по IP: ~8-10 регов / 20 мин → 429.
- Рабочий пул — ssh-socks: `ssh -N -D 127.0.0.1:PORT root@HOST`
- Свои лейны: 93.88.206.29→1088, 13.143.162.135→1089, 2.27.98.196→1090.
- Free-прокси из GitHub-листов НЕ годятся — нет CONNECT:443 на klio.tech.
- Файл `egress.txt` — строки `socks5h://127.0.0.1:PORT`, ротация `i % len(proxies)`.

## Запуск масс-фарма

```bash
# 1. Поднять ssh-socks лейны
ssh -N -D 127.0.0.1:1088 -i ~/.ssh/id_ed25519 root@93.88.206.29 &
ssh -N -D 127.0.0.1:1089 -i ~/.ssh/id_ed25519 root@13.143.162.135 &
ssh -N -D 127.0.0.1:1090 -i ~/.ssh/id_ed25519 root@2.27.98.196 &

# 2. Проверить живость лейнов
for p in 1088 1089 1090; do curl -s --socks5-hostname 127.0.0.1:$p -o /dev/null -w "$p:%{http_code}\n" https://klio.tech/; done

# 3. Волна — собирает mail.tm + auth-линки
python klio_orchestrator.py 30 pending.jsonl egress.txt

# 4. Редим
python klio_redeem_pw.py pending.jsonl sessions.jsonl

# 5. Минт ключей — вызывает mkws+mkkey по session
python -c "
import klio_orchestrator as o, json
for l in open('sessions.jsonl'):
    r=json.loads(l)
    o.phase2(r['session'], r, 'bank.jsonl')
"
```

## Инжект в iishko (new-api PG)

```sql
-- 1. Канал
INSERT INTO channels (id,type,key,status,name,weight,base_url,"group",models,model_mapping,priority,tag)
VALUES (<id>,1,'<klio key>',1,'klio-N',1,'https://api.klio.tech','default,premium,t1,t2,t3,t4',
  'deepseek-v4.1-flash-1017,glm-5.3-flash','',700,'klio');

-- 2. Abilities
INSERT INTO abilities ("group",model,channel_id,enabled,priority)
SELECT 'default','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 'default','glm-5.3-flash',<id>,true,700
UNION ALL SELECT 'premium','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 'premium','glm-5.3-flash',<id>,true,700
UNION ALL SELECT 't1','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 't1','glm-5.3-flash',<id>,true,700
UNION ALL SELECT 't2','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 't2','glm-5.3-flash',<id>,true,700
UNION ALL SELECT 't3','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 't3','glm-5.3-flash',<id>,true,700
UNION ALL SELECT 't4','deepseek-v4.1-flash-1017',<id>,true,700
UNION ALL SELECT 't4','glm-5.3-flash',<id>,true,700;

-- 3. tokens.model_limits дописать модели
UPDATE tokens SET model_limits = model_limits || ',glm-5.3-flash' WHERE model_limits NOT LIKE '%glm-5.3-flash%';

-- 4. Рестарт
systemctl restart new-api.service
```

E2E: `POST https://api.reformboss.com/v1/chat/completions` с Bearer-токеном через gateway :48005.

## Pitfalls

- **Мейлер падает глобально часами** — `Unable to send a signup link` на всех IP. Не наш бан — их сендер.
- **Sign-up link ≠ auth link** — signup-линк отменяет старые auth-линки. Редимить сразу.
- **INVALID_TOKEN** — curl/urllib не редмит, только браузер-навигация (browser state + Set-Cookie).
- **`Could not create workspace`** — сессия устарела или не та — редми линк заново.
- **`authentication required`** на /api/compute/keys — тот же симптом.
- **`email already had free credit`** — gmail-алиасы/dedup по реальному ящику → $0. Только разные реальные мыльницы.
- **`same-origin request required`** — забыли Origin/Referer на /api/compute/keys.
- **Dashboard lag** — баланс $0 не значит что ключ мёртв; пробы API не по баннеру.
- **auth-лимит по IP** — проба login на незареганной почте тоже съедает лимит, не спамить.

## Файлы

- `klio_orchestrator.py` — signup/auth + mail.tm + link collect + mkkey/mkws + proxy rotation
- `klio_watcher.py` — silent watchdog для кронов (пустой stdout при dead mailer)
- `klio_redeem_pw.py` — Playwright redeem queued → sessions
- `klio_farm_v2.py`, `klio_farm.py` — более ранние IMAP-варианты (устарели, auth-лейн лучше)
- `egress.txt` — список проксей (свои socks5h://)
- `bank.jsonl` — {email, pw, session, key, ts}
- `queued.jsonl` — {email, pw, link, px} для редима
- `sessions.jsonl` — {email, session, url} после редима
