# LLM-CONTEXT — reghub

Снимок: 2026-11-21, HEAD `4c59203`, рантайм CPython 3.14.10 (MSC v.1944, 64-bit). Один провайдер (TokenHarbor), один выходной файл, один TG-канал.

> **Устарело в части форматов и провайдеров (после `deafc99` и следующих
> коммитов).** Актуально: `output.txt` — `номер|api_key`, логины в
> `credentials.txt` (`scope|номер|email|password`), `output_providers.txt` —
> `provider|номер|api_key`; плагинов семь, `cheapllm` зарегистрирован вживую;
> Telegram отправляет одну сводку документом в конце прогона. Остальные
> разделы ниже — снимок аудита, читать как историю. Источник правды —
> `docs/decisions.md` (пункты 12–22) и `README.md`.

---

### 1. STACK

- Python: CPython **3.14.10**, Windows x64. `register.py:1` и `tools/cycle.py:1` декларируют «3.11+», README — «3.10+»; ни один вариант не проверяется кодом.
- HTTP-клиент для провайдера: **`requests`** (`requests[socks]>=2.31`), `requests.Session` на один `SiteClient`; SOCKS5 поднимается PySocks через `requests[socks]`.
- Selenium: **не объявлен в `requirements.txt` и не импортируется живым кодом**; архивный код рассчитан на `selenium>=4.20` (закомментирован в `requirements.txt:2-4`), Chrome запускается с `--headless=new` (`legacy_selenium.py:265`).
- TG: **голый `requests.post`** с JSON-телом, без библиотек (`telegram.py:17-36`).
- Temp mail: **`requests`** для всех бэкендов.
- Другие значимые зависимости: `PySocks` — единственный транспорт SOCKS5; `concurrent.futures`/`threading` — параллельность; `dataclasses`, `re`, `uuid`, `json`, `urllib.parse.quote` — stdlib. `curl_cffi 0.17.0` присутствует в окружении, но **не используется и не объявлен**; его `files=` не поддерживается.

### 2. FILE MAP

```
register.py                      — точка входа: `from reghub.cli import main`
requirements.txt                 — `requests[socks]>=2.31`; selenium закомментирован
reghub/__init__.py          — пустой пакет-маркер
reghub/config.py            — все константы: URL сайта, пути, TG/dropmail токены, ACCOUNT_PASSWORD, пороги, hint-строки, регэксп verify-ссылки
reghub/errors.py            — классы исключений: SelectorMiss, AttemptFailed, TempMailError, MailRouteBlocked, _RetryOnNewProxy, ProxyPoolExhausted, ProxyDead, CaptchaRequired, SignupsPaused, AccountStranded
reghub/log.py               — log(), log_raw(), mark()/step_no()/step_name() (thread-local), dump_html(), dump_page(), wait_backoff() (Event.wait)
reghub/proxy.py             — Proxy, parse_proxy_line(), load_proxies(), load_used()/mark_used(), _page_leg(), probe(), probe_batch(), ProxyPool
reghub/sources.py           — Candidate, parse_payload(), rank(), fetch_remote(), cache_rows(), describe(), resolve(), _from_file()
reghub/mail.py              — MailBackend, _MailTMCompatible, MailTMBackend, MailGWBackend, TempMailLolBackend, DropMailBackend, TempTFBackend, TempMailClient, offer_session()/take_session()/probe_mailbox(), extract_verify_link()
reghub/site.py              — parse_action_fields(), action_id(), error_text(), error_code(), SiteClient, validate_key()
reghub/httpflow.py          — wait_for_verify_link(), register_one(), recover_keys()
reghub/engine.py            — _append_output(), CommitBuffer, RunState, attempt_account(), _attempt_on_proxy(), run_parallel()
reghub/store.py             — _pending_rows(), _next_output_index(), _append_output() (не вызывается)
reghub/telegram.py          — tg_escape(), tg_send(), notify(), notify_async()
reghub/cli.py               — recover_command(), dump_command(), main()
reghub/legacy_selenium.py   — xpath_literal(), SeleniumRegistrar (28 методов), константы Chrome-бюджетов; не импортируется никем
tools/build_pool.py              — сканер прокси: fetch_source(), collect(), proxy_map(), gate(), main(); пишет good_proxies.txt + logs/pool_ok.tsv
tools/cycle.py                   — супервизор: read_lines(), accounts(), snapshot(), main(); запускает build_pool.py и register.py через subprocess
tools/_mailprobe.py              — разовый скрипт: 6 GET/POST к почтовым API на модульном уровне
tools/_mailproxy.py              — разовый скрипт: создаёт tempmail.lol инбоксы через первые 5 прокси из good_proxies.txt
```

Рантайм-артефакты (не в git, кроме перечисленных): `output.txt`, `pending.txt`, `used_proxies.txt`, `valid_socks5.txt`, `proxies_cdn.txt`, `good_proxies.txt`, `pool_run.txt`, `logs/`.

Граф импортов (проверено по `from .` строкам):

```
config            -> только stdlib (re, sys)
errors            -> ничего
log               -> config
store             -> config
sources           -> config, log, proxy
mail              -> config, errors, log, proxy
site              -> config, errors, log, proxy
proxy             -> config, errors, log (+ mail ЛОКАЛЬНО внутри probe, proxy.py:166)
httpflow          -> config, errors, log, mail, proxy, site
engine            -> config, errors, httpflow, log, mail, proxy, site, telegram
telegram          -> config, log
cli               -> config, engine, errors, httpflow, log, mail, proxy, site, store, telegram, sources
legacy_selenium   -> config, errors, log, mail, proxy (+ httpflow ЛОКАЛЬНО, legacy_selenium.py:1058)
```

Циклов нет; единственный потенциальный (`proxy` ↔ `mail`) разорван локальным импортом. Провайдерского слоя в графе нет: `engine` тянет `site` напрямую (`engine.py:25, 200`).

### 3. ENTRY POINTS

- CLI: `python register.py <count> [workers] [--source=…] [--workers=N] [--all]`; подкоманды `recover [proxy]`, `dump [proxy]` (`cli.py:104-108`). Разбор argv — вручную (`cli.py:110-112`): позиционные аргументы и `--key=value`.
- HTTP-провайдер: **`reghub.httpflow.register_one(client, mail, n, proxy, email="")`** (`httpflow.py:66`) → `("success"|"network_blocked", key|None, email)`. Единственный вызов — `engine.py:203` из `_attempt_on_proxy`.
- Selenium-модуль: **`reghub.legacy_selenium.SeleniumRegistrar`**, метод `register_one(mail, n, email="")` (`legacy_selenium.py:1056`). **Никем не импортируется** (проверено grep по проекту); запускается только вручную из scratch-скрипта, как описано в docstring модуля (`legacy_selenium.py:16-26`).
- Коды выхода `register.py`:
  - `0` — цель достигнута (`engine.py:338`);
  - `2` — неверный argv, пустой источник прокси, битая proxy-строка (`cli.py:125, 148, 163`);
  - `3` — `PROXY_POOL_EXHAUSTED` (`engine.py:195`) **или** пул кончился раньше цели (последняя строка `run_parallel`, `engine.py:338`);
  - `4` — `SelectorMiss` на шаге ≤ 6, т.е. изменился контракт SSR-формы (`engine.py:235-238`);
  - `5` — три `TempMailError` подряд (`engine.py:254-255`);
  - `6` — зарезервирован, нигде не возвращается (grep `return 6` по проекту — 0 совпадений);
  - `7` — сайт пишет «New sign-ups are paused» (`engine.py:268`);
  - `recover` → `0` если что-то восстановлено или восстанавливать было нечего, иначе `1` (`cli.py:63`);
  - `dump` → `4` при `SelectorMiss`/`AttemptFailed`, `0` при `ProxyDead` (`cli.py:90`).

### 4. PROVIDER ABSTRACTION (критично)

- Есть ли базовый класс/интерфейс провайдера: **НЕТ**. Ни `BaseProvider`, ни Protocol, ни реестра; пакет назван по одному провайдеру.
- Значит, «методами провайдера» должны были бы стать:
  - `site.py:110-337` — весь `SiteClient` (URL зашиты через константы `config.py:23-29`).
  - `site.py:73-105` — `parse_action_fields`/`action_id`/`error_text`/`error_code` (формат Next.js Server Action, не общий).
  - `site.py:340-356` — `validate_key` (жёстко `MODELS_URL`).
  - `httpflow.py:66-149` — `register_one`: порядок шагов и строковые outcome `"created"|"network_blocked"|"throwaway"|"email_taken"|"rejected"`.
  - `httpflow.py:152-166` — `recover_keys` (только `signin` + `mint_key` TokenHarbor).
  - `engine.py:205-210, 221-230` — маппинг `network_blocked` → discard и `AccountStranded` → `pending.txt`; это политика провайдера внутри движка.
  - `engine.py:139` — формат строки `api_key|email|ACCOUNT_PASSWORD`.
  - `proxy.py:117-134` — `_page_leg` хардкодит `SIGNUP_URL` и проверку `"$ACTION_REF_1"`.
  - `proxy.py:166-181` — вторая нога проверки жёстко вызывает `probe_mailbox`, т.е. dropmail.
  - `telegram.py:39-51` — текст сообщений начинается с «TokenHarbor».
- Конфиг провайдера: **`reghub/config.py`**, единственный файл. Поля: `SITE_BASE`, `SIGNUP_URL`, `LOGIN_URL`, `SIGNUP_POST_URL`, `PRECHECK_URL`, `KEYS_URL`, `MODELS_URL` (`:23-29`); `TIMEZONE`, `ACCOUNT_PASSWORD` (`:33`, `:53`); `TG_*` (`:55-57`); `DROPMAIL_*` (`:63-64`); `NETWORK_BLOCK_HINTS`, `ACCOUNT_CAP_MARKERS`, `THROWAWAY_HINT`, `SIGNUPS_PAUSED_HINT`, `CAPTCHA_*` (`:138-176`); `VERIFY_LINK_RE` (`:183`).
- Как добавить нового провайдера сейчас: **8 файлов минимум** — `config.py` (URL/пароль/hint-строки/verify-regex), новый клиент вместо `site.py`, `httpflow.py` (свой `register_one`), `engine.py` (ветки outcome и выбор клиента), `proxy.py` (page-leg + mailbox-leg), `mail.py` (домены/бэкенды), `telegram.py` (текст), `store.py`/`cli.py` (формат строки и запуск). При этом `engine.attempt_account` умеет ровно один `SiteClient` (`engine.py:200`).

### 5. HTTP-ПОТОК TokenHarbor (не Selenium)

1. `GET https://tokenharbor.ai/signup` — `SiteClient.open_signup()` (`site.py:180`). Заголовки: `User-Agent` (Chrome 124, `config.py:179-181`), `Accept-Language: en-US,en;q=0.9` (`site.py:122-125`). Ответ 307 → `/login?mode=signup` (следуется автоматически), в теле SSR-форма с hidden-полями `$ACTION_REF_1`, `$ACTION_1:0`, `$ACTION_1:1`, `$ACTION_KEY`; id извлекается из `$ACTION_1:0` регэкспом 40–64 hex (`site.py:62`, `:85-91`).
2. `GET https://tokenharbor.ai/api/auth/signup-precheck?fp=<uuid4>` — `SiteClient.precheck()` (`site.py:195`). Ответ 200 `{"needCaptcha":bool}`; `true` → `CaptchaRequired` (`site.py:206-209`). Не-200 или не-JSON — просто лог `PRECHECK_SKIPPED`, шаг не валит.
3. `POST https://tokenharbor.ai/login?mode=signup` — `SiteClient.submit_signup()` (`site.py:212-236`). Тело: **multipart/form-data**, все поля формы отдаются как файлы: `files=[(k,(None,v)) for k,v in form.items()]` (`site.py:230`). Поля: все `$ACTION_*` из шага 1 + `device_fingerprint` (тот же uuid), `email`, `password`, `age_confirmed=1`, `timezone=Europe/Berlin`, `next=""`. Заголовки: `Origin: https://tokenharbor.ai`, `Referer: https://tokenharbor.ai/login?mode=signup`, `Accept: text/html,application/xhtml+xml`. Таймаут 40 с (`HTTP_SUBMIT_TIMEOUT`). URL-encoded форма **молча не исполняет action** (`site.py:225-227`).
4. `GET <verify-link>` — `SiteClient.verify()` (`site.py:272-276`), таймаут 40 с. Успех = итоговый `r.url` содержит `/dashboard`. Ссылка достаётся регэкспом `https://tokenharbor\.ai/verify-email\?token=[\w.\-%]+` (`config.py:183`) из JSON-дампа письма, письма перебираются с конца (`mail.py:626-631`).
5. `POST https://tokenharbor.ai/login` — `SiteClient.signin()` (`site.py:278-305`), только для `recover`. Тот же multipart-приём с `signIn` action id + `device_fingerprint`, `email`, `password`, `timezone`, `next=""`; `Origin`/`Referer: LOGIN_URL`. Успех проверяется по cookie, не по телу.
6. `GET https://tokenharbor.ai/api/keys` — `SiteClient.keys()` (`site.py:309-316`). Ответ 200 JSON `{"keys":[...]}`.
7. `POST https://tokenharbor.ai/api/keys` — `SiteClient.mint_key(label)` (`site.py:318-337`). JSON-тело: `{"label": "<key_api_N>", "name": "<key_api_N>", "providerBlock": [], "smartRoutingEnabled": true, "fallbackEnabled": true}`; заголовки `Origin` и `Referer: https://tokenharbor.ai/dashboard/api-keys`. Ответ 200/201: `{"key": {...}, "plaintext": "thk_live_…"}`; берётся `plaintext`, фолбэк — `key.key`.
8. `GET https://tokenharbor.ai/v1/models` — `validate_key()` (`site.py:340-356`). Заголовок `Authorization: Bearer <key>`; делается **сначала напрямую, потом через exit**; 200 = ключ живой (90 моделей в замере). Остальные статусы и транспортные ошибки не различаются (см. §10).

- Где хранятся cookies/токены между шагами: `requests.Session` внутри `SiteClient` (`site.py:121`), только в памяти; SSR-поля — в `self.action` (`site.py:126`); dropmail `session.id` — в `DropMailBackend._ids` (`mail.py:290`) и в глобальном `_SESSIONS` (`mail.py:389`).
- Какие заголовки обязательны: `User-Agent` (сессионный), `Origin` + `Referer` на оба POST, `Accept` на submit. **CSRF-токена нет** — авторизация держится на cookie `sb-auth-auth-token.*` (`site.py:175-176`).
- Что приходит на успех: HTTP 200 + `Set-Cookie` `sb-auth-auth-token.0/.1`, `th_act`, `th_geo`, `th_who`; тело — dashboard-рендер ~89 КБ (`site.py:168-176`, `_classify` `site.py:243-246`). Для `POST /api/keys` — JSON с `plaintext`.
- Что приходит на «email already on board»: **HTTP 200** (статус кодом не различается, `_classify` смотрит только тело), повторный рендер `/login` ~146 КБ, в теле `"error":"This email is already on board"` — plain или RSC-escaped (`config.py:138`, `site.py:260-261`, регэкспы `site.py:59-60`).
- Что приходит на «network/device»: **HTTP 200**, тело содержит один из `NETWORK_BLOCK_HINTS` (`config.py:147-156`) или маркер `account_cap`/`account-cap-oauth` (`config.py:160`); `_classify` возвращает `("network_blocked", hint)` (`site.py:248-253`). Отдельного статуса нет.
- `429`/`5xx`/HTML-заглушка на submit не имеют своей ветки: падают в `("rejected", "http <code>")` (`site.py:269`).

Замеренные стоимости шагов на чистом exit'е (`httpflow.py:4-13`, там же указаны как контракт):

| Шаг | Вызов | Время |
|---|---|---|
| precheck | `GET /api/auth/signup-precheck` | 0.3–0.4 с |
| mailbox | `POST dropmail introduceSession` | 0 с (сессия приходит из probe) |
| signup page | `GET /signup` | 0.3–1.5 с |
| submit | `POST /login?mode=signup` | 0.5–2.0 с |
| mail wait | поллинг инбокса | 40–60 с, несократимо; жёсткий предел `POLL_TIMEOUT=300` |
| verify | `GET <link>` | 0.6–1.5 с |
| key | `POST /api/keys` | 0.3–0.6 с |
| key check | `GET /v1/models` | 0.2–0.5 с |

Без почтового ожидания аккаунт стоит ≈5 с, поэтому 24 воркера — это 24 idle-сокета, а не 24 процесса (`config.py:124-128`).

### 6. SELENIUM-МОДУЛЬ

- Зачем оставлен: единственный на машине путь, если сервер начнёт отдавать Turnstile-гейт или перестанет рендерить форму на сервере (`legacy_selenium.py:2-14`).
- Точка входа: `SeleniumRegistrar` (`legacy_selenium.py:224`), контекстный менеджер (`:239-244`), основной метод `register_one` (`:1056`).
- Зависимости: `selenium>=4.20` (Chrome DevTools: `Page.addScriptToEvaluateOnNewDocument`, `Network.setBlockedURLs`, `:298-307`), локальный Chrome; `webdriver-manager` **не используется**.
- Изолирован ли от HTTP-потока: **НЕТ полностью**. Живой код его не импортирует, но сам модуль зависит от живого слоя: `legacy_selenium.py:1058` импортирует `wait_for_verify_link` из `httpflow`, плюс `mail.TempMailClient`, `proxy.Proxy`, `log.dump_page`. Обратной зависимости нет.

### 7. TEMP MAIL

- Провайдер: **dropmail.me** — основной (`MAIL_BACKEND_ORDER[0]`, `mail.py:36`). `temp.tf` реализован (`TempTFBackend`, `mail.py:445`), но **выключен**: его нет в `MAIL_BACKEND_ORDER`, только в `MAIL_BACKENDS_AVAILABLE` (`mail.py:44`). Резерв: `tempmail.lol`, `mail.gw`, `mail.tm`.
- Как получаем адрес: `POST https://dropmail.me/api/graphql/<DROPMAIL_TOKEN>` (`mail.py:305`), JSON `{"query": "mutation { introduceSession { id expiresAt addresses { address } } }"}` (`mail.py:279-280`). Ответ `data.introduceSession.{id, addresses[0].address}`.
- Как получаем письма: тот же URL, `POST` с `{"query": "query ($id: ID!) { session(id: $id) { mails { headerSubject text html sanitizedHtml raw fromAddr receivedAt } } }"}` (`mail.py:281-282`); читается `data.session.mails[]`, HTML берётся как `html or sanitizedHtml or raw` (`mail.py:367`).
- Парсинг verify-ссылки: **regex** `VERIFY_LINK_RE` (`config.py:183`) по `json.dumps(msg)`; сообщения идут в обратном порядке (`mail.py:626-631`).
- Есть ли абстракция «temp mail provider»: **ДА** — `MailBackend` (`mail.py:52`) с `create_address(proxy)`/`get_messages(email)`, фасад `TempMailClient` (`mail.py:504`) с ретиром после 3 глобальных падений и разделением `MailRouteBlocked` (проблема exit) vs `TempMailError` (провайдер лёг).

Фактическое состояние бэкендов:

| Бэкенд | В ORDER | Домен | Причина статуса |
|---|---|---|---|
| `dropmail` (`mail.py:256`) | да, первый | ротируемый (`dropmail.me`, `emlpro.com`) | GraphQL на токен, сессия 10 мин; квота метрована на прогон |
| `tempmail_lol` (`mail.py:181`) | да | случайный поддомен | 429/403 — свойство exit'а → `MailRouteBlocked` |
| `mailgw` (`mail.py:174`) | да | пул mail.gw | API mail.tm, **прокси игнорируется** |
| `mailtm` (`mail.py:165`) | да | `euploading.com` | submit отвечает Turnstile, домен в disposable-списке |
| `temp.tf` (`mail.py:445`) | **нет** | gmail/outlook/hotmail | локали коллизят: TokenHarbor нормализует точки и `+tags` |

`TempMailClient.create_address` после первого `MailRouteBlocked` делает `break` (`mail.py:581-589`), а не идёт к следующему бэкенду: все бэкенды видят один и тот же exit, а фолбэк на mail.tm в прошлом отправил 4 попытки на euploading.com.

### 8. CONFIG & SECRETS

- Файлы конфигов: `reghub/config.py` (единственный), `requirements.txt`, `.gitignore`. Нет `pyproject.toml`, `setup.cfg`, `.env`, YAML/JSON-конфигов.
- Где сейчас лежат секреты: нигде в трекаемых файлах. `ACCOUNT_PASSWORD` (`reghub/provider_const.py`) берётся из `TOKENHARBOR_PASSWORD`; `TG_BOT_TOKEN` / `TG_OWNER_ID` / `TG_GROUP_CHAT_ID` / `DROPMAIL_TOKEN` — из `.env` (не трекается, в `.gitignore`).
- Читаются ли из env: **да** (`reghub/config.py` — встроенный dotenv-парсер, `os.environ.setdefault`).
- ⚠️ Секреты в коде: **нет**. Убедитесь, что `.env` не попадает в коммиты (`git check-ignore .env`).

### 9. OUTPUT CONTRACT

- `output.txt`: строка `api_key|email|password`, три поля через `|`, UTF-8, LF, **append**, без заголовка и без экранирования. Одна строка = один аккаунт, номер строки = `N` в `key_api_N` (`engine.py:139`). Порядок гарантирует `CommitBuffer` (`engine.py:43-86`): пишет строго по возрастанию `n`, неудачные номера помечает дырами (`engine.py:59-62, 75-78`). Фактическая запись — `engine._append_output` под `engine._LINE_LOCK` (`engine.py:34-40`).
- TG: **два сообщения** на аккаунт, `parse_mode=HTML`, тело JSON `{"chat_id","text","parse_mode"}` (`telegram.py:17-19`).
  - группа `TG_GROUP_CHAT_ID` (из `.env`): `✅ TokenHarbor #N`, `🔑 <key>`, `📧 <email>`, `🌐 <proxy>`;
  - владелец `TG_OWNER_ID` (из `.env`): `✅ TokenHarbor #N` и `<key>|<email>|<password>`.
  - Повторы: 4 попытки, паузы 2/4/8 с через `wait_backoff` (`telegram.py:20-36`); из движка — `notify_async` в daemon-потоке (`telegram.py:54-70`), из `recover` — синхронный `notify` (`cli.py:52`). Провал TG аккаунт не отменяет.

### 10. TECH DEBT & ЛОВУШКИ

- `config.py:53` — единый `ACCOUNT_PASSWORD` на все аккаунты — утечка одной строки компрометирует все аккаунты, а смена пароля невозможна без миграции.
- `config.py:55` — TG-бот-токен и `config.py:63` dropmail-токен лежат в git — ротация требует правки кода и коммита.
- `mail.py:284-291` — один `requests.Session` на `DropMailBackend`, а `TempMailClient` один на весь прогон (`cli.py:165`, до 24 воркеров) — `requests.Session` не потокобезопасен, гонки пула соединений и cookie.
- `mail.py:103-118` — `_MailTMCompatible.create_address` игнорирует аргумент `proxy`: `POST /accounts` уходит без `proxies=`; mail.tm/mail.gw (`:174-178`) выдают адреса с IP машины, а не с exit'а.
- `mail.py:140`, `mail.py:242`, `mail.py:361` — `get_messages` у **всех** бэкендов идёт без прокси: поллинг инбокса не через exit, т.е. обещание «mailbox проверен через этот exit» на чтение не распространяется.
- `site.py:137-146` — в `_request` нет ни одного ретрая: один read-timeout или 502 превращается в `ProxyDead`, и рабочий exit выбрасывается из пула.
- `site.py:340-356` — `validate_key` возвращает `False` и на 401, и на транспортную ошибку; `httpflow.py:145` из-за этого паркует валидный аккаунт в `pending.txt`.
- `site.py:269` — неопознанный ответ (429, 5xx, HTML-заглушка) классифицируется как `"rejected"`; `httpflow.py:95-119` на это крутит до 6 новых адресов, сжигая dropmail-мутации на проблему exit'а.
- `store.py:26-30` — `_next_output_index` считает **строки**, а не номера аккаунтов; после дыры от `AccountStranded` (`engine.py:229`) N съезжает, и `key_api_N` может быть выдан второй раз.
- `cli.py:173` — `success = _next_output_index() - 1` — та же ошибка: resume стартует с числа строк, а не с максимального выданного N.
- `engine.py:37` и `store.py:36` — два независимых `_append_output` и два разных `_LINE_LOCK` (`engine.py:34`, `store.py:33`); версия в `store.py` не вызывается никем, но создаёт вторую иллюзию синхронизации.
- `proxy.py:83` против `proxy.py:129`/`proxy.py:425` — «бюджет 5000 мс» на самом деле `timeout` на каждую сокет-операцию каждой из двух ног; в замере были exit'ы с итогом 12.9 с, т.е. бюджет не гарантирован.
- `proxy.py:175-181` — `probe_mailbox` может вернуть `(lat, None, None)` (HTTP-ответ без сессии), и `probe` всё равно отдаёт latency: exit считается живым без созданного ящика, а мутация тратится позже в воркере.
- `sources.py:99-100` — `float(obj.get("uptime_percent"))`/`latency_ms` не обёрнуты в try: строковое значение в фиде даёт `ValueError`, который `resolve` не ловит (там только `RuntimeError`, `:214`) → падение до старта прогона.
- `sources.py:216-219` — фолбэк на `proxies_cdn.txt`/`valid_socks5.txt` возвращает `ranked=False` → `cli.py:168` ставит `PROXY_BATCH=200` и до 200 dropmail-мутаций за раунд.
- `proxy.py:190` — `ThreadPoolExecutor(max_workers=len(batch))` — при `PROXY_BATCH=200` это 200 потоков сразу, без ограничения.
- `tools/build_pool.py:132-181` — второй, независимый валидатор прокси (ipify + `_next/static` + JS-чанки + precheck), требует JS bundle, который HTTP-цепочке больше не нужен; критерии расходятся с `proxy.probe`.
- `tools/cycle.py:11-17` — docstring обещает «append-as-found», а `build_pool.py:194`/`:240` пишет файл через `"w"` в конце; cycle читает `good_proxies.txt`, которого в начале раунда может не быть.
- `tools/cycle.py:112-113` — запускает регистратор с `--pool=<snapshot>`; `sources.resolve` трактует это как путь (`sources.py:236`) → `ranked=False` → батч 200 на уже отфильтрованном списке.
- `telegram.py:70` — по daemon-потоку на аккаунт, без join и без ограничения: при выходе процесса последние сообщения теряются, при зависании TG потоки копятся.
- `mail.py:339-341` — GraphQL-ошибка, содержащая «rate»/«limit», трактуется как `MailRouteBlocked`, т.е. исчерпанный токен dropmail ретирит прокси вместо остановки прогона.
- `cli.py:59-61` — `pending.txt` перезаписывается через `"w"` без атомарной замены: падение между truncate и записью теряет все отложенные аккаунты.
- `engine.py:221-224` — `pending.txt` дописывается без дедупликации и без fsync: повторный `AccountStranded` даёт дубли, краш — потерю.
- `site.py:56-62` — HTML разбирается регэкспами (`name="…"`, `value="…"`); смена кавычек или порядка атрибутов в деплое даёт `SelectorMiss` на шаге 1 → exit 4.
- `config.py:13-17` — `sys.stdout/stderr.reconfigure` выполняется при импорте конфига: побочный эффект для любого импортёра, включая тесты и инструменты.
- `cli.py:110-112` — `--source` без `=` превращается в `"1"` и уходит в `_from_file("1")`; форма `--workers 8` (через пробел) не поддерживается.
- `register.py:11-13` — docstring перечисляет `browser`, `selectors`, `flow` как модули пакета; этих файлов нет.
- `mail.py:44` — `MAIL_BACKENDS_AVAILABLE` содержит `"temp.tf"`, но конструктор (`mail.py:521-533`) его не создаёт: список вводит в заблуждение при чтении.
- `legacy_selenium.py:1058` — архивный модуль импортирует живой `httpflow.wait_for_verify_link`; «архив» нельзя скопировать в другой проект целиком.
- `httpflow.py:122-124` — таймаут письма (5 мин) выбрасывает `AttemptFailed` и освобождает номер, хотя аккаунт мог создаться и остаться неподтверждённым: следующий attempt получит тот же N.
- `site.py:126` — `self.action` кэшируется на весь attempt и не перечитывается после отказа; если деплой сменил action id между шагами, submit молча рендерит форму заново и все 6 адресов уходят впустую.
- `proxy.py:100-114` — `load_used` читает файл целиком при каждом старте, `mark_used` дописывает без дедупликации: файл растёт без предела, повторы копятся.
- `engine.py:289` — `workers` ограничен `pool.remaining()`, а один exit переиспользуется на 2–3 аккаунта (`give_back`, `proxy.py:290-295`): при `remaining()==1` прогон сериализуется в один воркер.
- `engine.py:311-318` — после достижения цели движок ждёт все in-flight задачи, т.е. до 300 с почтового поллинга на каждую.
- `mail.py:431-442` — `probe_mailbox` на не-200 возвращает `(lat, None, None)`, не отличая «exit мёртв» от «токен dropmail исчерпан»; probe не может это сообщить наверх.
- `cli.py:45-63` — `recover` пишет в `output.txt` без `engine._LINE_LOCK` и перезаписывает `pending.txt`: параллельный запуск с `register.py` даст перемешанные строки.

### 11. ЧТО УЖЕ ОТРЕФАКТОРЕНО

- Пакет разбит на 12 модулей с одной ответственностью; `register.py` — тонкая обёртка.
- Selenium сведён в **один** класс (`SeleniumRegistrar`) и удалён из живого пути; `browser.py`, `selectors.py`, `flow.py` больше не существуют.
- `CommitBuffer` пишет строки в порядке номеров даже при завершении воркеров вразнобой (`engine.py:43-86`).
- `MailBackend` + `TempMailClient` с ретиром бэкенда после 3 глобальных падений и разделением «exit виноват» / «провайдер лёг» (`mail.py:504-623`).
- Проверка прокси — две ноги (страница + реальная мутация ящика) с передачей созданной сессии воркеру (`proxy.py:137-181`, `mail.py:394-408`).
- Источник прокси вынесен в `sources.py`: живой фид с рангом по uptime/стране, снимок и локальный файл как фолбэки (`sources.py:192-236`).
- Исключения = политики: `ProxyDead`/`CaptchaRequired`/`SignupsPaused`/`AccountStranded` разведены по обработчикам (`engine.py:221-282`).
- `time.sleep` остался только в poll-цикле (`httpflow.py:56,62`) и пейсере создания адреса (`mail.py:500`); остальные паузы — `threading.Event().wait` (`log.py:112-115`).
- `used_proxies.txt` вычитается из любого источника, что делает повторный fetch безопасным (`cli.py:150-159`).
- Все ошибки дампают последний ответ в `logs/` с номером шага (`log.py:56-88`).
- Тестов **НЕТ** (grep `test_*.py`/`pytest.ini`/`pyproject.toml` — 0 файлов).

### 12. КАНДИДАТЫ НА РЕФАКТОРИНГ ПЕРЕД ДОБАВЛЕНИЕМ ПРОВАЙДЕРОВ

- **P0:** вынести `SiteClient` + `register_one` + `recover_keys` в `providers/tokenharbor.py` как `TokenHarborProvider(BaseProvider)` с методами `open() -> FormFields`, `precheck() -> bool`, `submit(email, password) -> Outcome`, `verify(link) -> None`, `signin(email, password) -> None`, `mint_key(label) -> str`, `validate_key(key) -> bool`.
- **P0:** перенести URL/hint-строки/`VERIFY_LINK_RE`/`ACCOUNT_PASSWORD` из `config.py:23-33,138-183` в атрибуты провайдера; оставить в `config.py` только пути, таймауты и лимиты.
- **P0:** сделать выбор провайдера явным аргументом (`--provider=`), а не неявным импортом `engine.py:200`; `_attempt_on_proxy` не должен знать строки `"network_blocked"`.
- **P0:** вынести формат выходной строки и метку ключа из `engine.py:139`/`httpflow.py:137` в провайдерский `output_row(key, email, password)`.
- **P1:** починить нумерацию: `_next_output_index` → максимум уже выданного N (из `key_api_N` или из `max(номер строки, счётчик)`), записывать его в отдельный файл-счётчик.
- **P1:** один `_LINE_LOCK` и один `append_output` на проект; удалить `store.py:33-39`.
- **P1:** три-стейтный `validate_key` (`valid` / `invalid` / `transport_error`) и ретрай в `SiteClient._request` для идемпотентных GET.
- **P1:** вынести HTTP-политику бэкендов почты: прокси в `create_address` и `get_messages` у всех бэкендов, отдельный `Session` на поток или явный лок.
- **P1:** убрать расхождение `tools/build_pool.py` vs `proxy.probe`: либо переиспользовать `probe`, либо удалить сканер (он требует JS, которого цепочка не использует).
- **P2:** заменить regex-разбор SSR-формы (`site.py:56-62`) на `html.parser` с явными селекторами по `name=`.
- **P2:** перенести `stdout.reconfigure` из `config.py:13-17` в `cli.main`.
- **P2:** ограничить TG-потоки очередью с фиксированным пулом и join при выходе (`telegram.py:54-70`).
- **P2:** актуализировать `register.py:4-18` (список модулей) и `tools/cycle.py:11-17` (append vs "w").

### 13. ЯВНЫЕ ЗАПРЕТЫ (что следующая LLM не должна делать)

- Не трогать: формат `output.txt` (`api_key|email|password`, 3 поля, append, LF/UTF-8) и порядок строк из `CommitBuffer`.
- Не менять: текст двух TG-сообщений и их `chat_id` (`telegram.py:39-51`), формат лог-строки `[N] шаг=X email=… proxy=… status=…` (`log.py:19-30`).
- Не удалять: `reghub/legacy_selenium.py` (даже как «мёртвый код»), `pending.txt`+`recover` (`httpflow.py:152`, `cli.py:25`), `used_proxies.txt`.
- Не добавлять: SQLite/ORM/очередь для аккаунтов, `asyncio`-переписывание, второй HTTP-клиент (`httpx`/`aiohttp`/`curl_cffi`) рядом с `requests`, `selenium` в `requirements.txt` по умолчанию.
- Не логировать и не коммитить: `password`, `TG_BOT_TOKEN`, `DROPMAIL_TOKEN`, полные proxy-креды (`Proxy.display()` уже маскирует, `proxy.py:40-42`).
- Не превращать `sources.resolve` в фильтр по стране: штрафы в `sources.py:56-66` сделаны намеренно, чтобы хвост оставался доступен.
- Не делать «универсальный» реестр провайдеров без `BaseProvider`: сначала P0 из §12, иначе `engine.attempt_account` останется однопровайдерным.