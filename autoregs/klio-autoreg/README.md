# klio-autoreg

Autoreg pipeline for klio.tech free-credit LLM keys (deepseek-v4.1-flash-1017, glm-5.3-flash).

## Быстрый старт

Цикл: собрать magic-ссылки → заредимить в браузере → сминтить workspace + ключ → проверить ключ.

### Требования
- Python 3.10+
- Google Chrome (redeem идёт через Playwright, headful, по пути `C:/Program Files/Google/Chrome/Application/chrome.exe`)
- SOCKS5-лейны для ротации egress (не обязательно, но снимает IP-лимит)

### 1. Зависимости

```bash
pip install requests pysocks playwright
```

`urllib` — stdlib. `requests` + `pysocks` нужны только для прокси-режима.

### 2. Пул проксей (опционально)

`egress.txt`, по одной строке на лейн:

```
socks5h://127.0.0.1:1088
socks5h://127.0.0.1:1089
socks5h://127.0.0.1:1090
```

Без файла signup упирается в лимит ~8–10 регистраций / 20 мин с одного IP.

### 3. Волна на N аккаунтов (основной путь)

```bash
python run.py proxies --limit 250 --keep 40     # свежий egress.txt, обязательно перед волной
python run.py batch -n 20                       # 20 акков -> 20 ключей в bank.jsonl
```

`batch` идёт stage'ами параллельно, а не в цикле: ящики → отправка (по одному прокси на акк) → ожидание ссылок всеми воркерами сразу → redeem → минт ключей → проверка каждого ключа. В конце печатает `batch done: X/N live keys` и пишет `batch_report.json`.

```bash
python run.py batch -n 20 --providers neighbours --mint-workers 4 --resume
python run.py batch -n 5 --redeem-lanes 2      # редим тоже через прокси
```

> **Прокси нужны именно на отправку.** klio режет ~8–10 signup-запросов на IP, поэтому один прокси = один аккаунт. На redeem прокси не обязателен (`--redeem-lanes 0` по умолчанию): там лимитов нет, а бесплатный прокси к этому времени обычно уже дохлый — при ошибке `redeem` сам ретраит прямым IP.

### Отдельные шаги

```bash
python run.py collect -n 30              # pending.jsonl  {email, pw, link, ws, px}
python run.py redeem                     # sessions.jsonl {email, ws, session}
python run.py mint                       # bank.jsonl     {email, ws, session, key, ts}
python run.py check                      # проверка ключей через API
python run.py status                     # счётчики по файлам
python run.py actions --refresh          # живые Next-Action id (ротируются на деплое)
python run.py proxies                    # свежий egress.txt (живые прокси до klio)
python run.py proxies --check-only       # перепроверить текущий egress.txt
```

Флаги: `--dir PATH`, `collect --proxies FILE`, `collect --lane auto|signup|auth`, `collect --providers mailtm,neighbours`, `redeem --chrome PATH`, `redeem --headless`, `redeem --proxies FILE`, `check --model NAME`, `all --skip-check`, `proxies --limit N --keep N`.

### Прокси

`egress.txt` — по одному `http://ip:port` или `socks5h://ip:port` на строку. `collect` крутит их по кругу на каждый акк, `redeem` поднимает отдельный браузер на каждый прокси.

```bash
python run.py proxies --limit 300 --keep 40   # спарсить и проверить ~500 бесплатных
python run.py collect -n 5 --proxies egress.txt
python run.py redeem --proxies egress.txt
```

`proxy_finder.py` берёт списки из `proxy-scraper.de` (обновляются каждый час, лучшие сверху) и оставляет только те, что реально отдают `200` на `https://klio.tech/auth`. прокси дохнут — не беда: `klio_autopilot` пробует до 4 разных на попытку.

### Автопилот

`klio_autopilot.py` — один аккаунт за запуск, рассчитан на шедулер (каждые ~10 мин): свежий ящик → отправка через прокси → ссылка → redeem → ключ → проверка API. Как только ключ живой (`200`), пишет `.autopilot_done` и больше не трогает klio.

```bash
python klio_autopilot.py --dir . --proxies egress.txt --lane signup
```

> **Две лейны.** `signup` (`createOrganizationWithMagicLink`) начисляет free credit, `auth` (`sendMagicLink`) только логинит — аккаунт с неё стартует с $0 (`402 insufficient_credit`). `--lane auto` (дефолт) пробует signup, затем auth. Пока мейлер klio лежит на signup (`Unable to send a signup link`), auto отдаёт ссылки через auth, но ключи будут без кредита — ждать восстановления signup или гонять `--lane signup`.

> Server-action id меняются на каждом деплое (старый → `404 Server action not found.`). `klio_actions` вытаскивает их из JS-чанков и кэширует на 30 мин; при 404 автоматически переискивает.

> Ссылки одноразовые, живут ~10 мин. `collect` и `redeem` гонять подряд, не разносить по времени: новая signup-ссылка убивает более ранние auth-ссылки.

### Напрямую (без run.py)

```bash
python klio_orchestrator.py 30 pending.jsonl egress.txt
python klio_redeem_pw.py pending.jsonl sessions.jsonl --chrome "D:/Chrome/chrome.exe"
python klio_orchestrator.py --mint sessions.jsonl --bank bank.jsonl
```

Redeem идёт в headful Chrome (автопоиск `chrome.exe`, переопределяется `--chrome`/`CHROME_PATH`), достаёт `__Secure-better-auth.session_token`, повторный запуск пропускает уже обработанные email.

### 4. Проверить один ключ вручную

```bash
curl -sS https://api.klio.tech/v1/chat/completions \
  -H "Authorization: Bearer <KEY>" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek/deepseek-v4.1-flash-1017","messages":[{"role":"user","content":"say ok"}]}'
```

`200` + заголовок `X-Klio-Cost-Micros` — ключ живой. `401` — ключ/сессия мёртв.

### Только почта (отладка)

```bash
python mail_provider.py mailtm
python mail_provider.py neighbours
```

### Файлы прогона

| Файл | Кто пишет | Содержимое |
|---|---|---|
| `egress.txt` | вручную | `socks5h://...` по строке |
| `pending.jsonl` | `klio_orchestrator.py` | `{email, pw, link, ws, px}` |
| `sessions.jsonl` | `klio_redeem_pw.py` | `{email, ws, session}` |
| `bank.jsonl` | `phase2` | `{email, ws, session, key, ts}` |

## Flow
1. `POST klio.tech/signup` (`createOrganizationWithMagicLink` — grants free credit) OR `POST klio.tech/auth` (`sendMagicLink` — login only, $0). Action ids rotate per deploy; `klio_actions` discovers them from the bundle.
2. Magic-link lands on mail.tm (`euploading.com`) — poll `api.mail.tm/messages`.
3. Redeem link ONLY in browser (curl → INVALID_TOKEN; Playwright → Network.getCookies → `__Secure-better-auth.session_token`).
4. `POST /api/workspaces {"name":"X"}` + `POST /api/compute/keys {"name":"x"}` with session cookie → key.

## Files
- `run.py` — единая точка входа: `collect / redeem / mint / check / status / actions / proxies / all`
- `klio_actions.py` — discovery + кэш Next-Action id (переживает деплои)
- `proxy_finder.py` — спарсить/проверить бесплатные прокси → `egress.txt`
- `klio_autopilot.py` — один аккаунт за запуск, для шедулера
- `mail_provider.py` — 5 pluggable mail backends (mail.tm / neighbours.sh / 1secmail / guerrillamail / t-online IMAP), unified `create()` + `wait_link()`
- `klio_orchestrator.py` — signup/link collection via rotating proxies: `klio_orchestrator.py N pending.jsonl egress.txt`
- `klio_watcher.py` — silent watchdog, fires wave when mailer recovers
- `klio_redeem_pw.py` — Playwright redeem queued links → sessions.jsonl
- `klio_farm.py` / `klio_farm_v2.py` — earlier IMAP skeletons
- `klio_link_redeem.py` — helper
- `GUIDE.md` — полный гайд с лимитами, endpoints, SQL-инжектом в new-api

## Limits
- Free credit $5/account; usable without card = $1.
- No request rate limit observed (~40 calls no 429); cap is money.
- mail.tm accepted AND grants credit; gmail aliases → `email already had free credit` → $0.
- Signup action is IP-rate-limited (~8-10 regs/20min/egress) → rotate SOCKS.
- Their mailer goes down for hours at a time — `Unable to send a signup link`.
