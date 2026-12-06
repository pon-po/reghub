<div align="center">

<img src="assets/alstack-banner.svg" width="900" alt="@AlStack - free-tier farms, live proxy pools, API research">

<br>

<a href="https://t.me/AlStack"><img src="assets/alstack-badge.svg" alt="Telegram: @AlStack"></a>

</div>

<!-- ALSTACK-PROMO -->

> **Published from the [t.me/AlStack](https://t.me/AlStack) channel** (`@AlStack`) - free-tier farms,
> live proxy pools and API research. Every tool here gets built, measured and torn apart in the channel
> before it becomes a repo; the limits in the docs are the ones that were actually hit.
> What the channel publishes: [CHANNEL.md](CHANNEL.md).

# unrestricted.sh autoreg

Регистрация аккаунтов на `unrestricted.sh` без браузера: Turnstile через 2captcha,
magic-link по IMAP, ключ `unr_sk_*` через Next-Action эндпоинт `/keys`.
Плюс ферма с управлением egress-адресами и OpenAI-совместимый шим-ротатор
для new-api.

Сервис: uncensored-модели (`qwen3.8-27b-uncensored`, 262 144 ctx, $1.00 in / $0.10 cached / $2.00 out).
Триальный бонус приветствия — $0.50 на аккаунт.

## Состав

| Файл | Что делает |
|------|------------|
| `ur_reg.py` | один аккаунт: капча → magic-link → verify → wallet → ключ. Печать — JSON-строка |
| `mail_reader.py` | IMAP-ридер magic-link ссылки: одно соединение, все папки, декод quoted-printable |
| `farm.py` | пул аккаунтов × пул egress: паузы по 429/пустым аккаунтам, кап кредитов на адрес |
| `keycheck.py` | живая проверка `unr_sk_*` (`GET /v1/models`), с шагом и браузерным UA |
| `ur_shim.py` | OpenAI-совместимый шим: ротация ключей из банка, деад-лист, `/status` |

## Установка

```bash
python -m pip install requests
cp proxies.txt.example proxies.txt   # вписать свои egress (http/socks5/direct)
```

Переменные окружения (см. `.env.example`):

```bash
export TWOCAPTCHA_KEY=...            # обязателен: один решённый Turnstile на попытку
export UR_MAIL_HOST=root@vps         # опционально: где крутить mail_reader.py
export UR_NEXT_ACTION=...            # хэш Next-Action, меняется при деплое сервиса
```

## Запуск

```bash
# один аккаунт
python ur_reg.py "user@domain:imap_password" "http://user:pass@host:port"

# ферма: 8 потоков, 100 аккаунтов из пула
python farm.py pool.txt 8 100

# проверка банка ключей
python keycheck.py bank.jsonl 1.0

# шим для new-api
UR_PORT=48016 UR_BANK=/opt/ur-shim/bank.jsonl python ur_shim.py
```

Канал в new-api: тип OpenAI, base URL `http://127.0.0.1:48016`, ключ канала — любой
(шим сам подставляет ключ из банка), модели — имена из каталога сервиса.

## Как всё устроено

1. **Капча.** `POST 2captcha in.php` с `method=turnstile` и sitekey `0x4AAAAAAE0Ejmo0NV9mf20B`.
   Токен подставляется в заголовок `x-captcha-response` — именно он, а не `cf-turnstile-response`.
   Без токена сервис отвечает `400 {"code":"MISSING_RESPONSE"}`.
2. **Регистрация.** `POST /api/auth/sign-in/magic-link` с телом
   `{email, callbackURL, newUserCallbackURL, errorCallbackURL}` и заголовками `x-signup-device`,
   `x-signup-context`, `x-signup-automation`. Ответ `200 {"status":true}` = письмо поставлено в очередь.
3. **Письмо.** Читается по IMAP: одно соединение на всё ожидание, скан всех папок
   (INBOX/Junk/Spam/Bulk + список сервера), `get_payload(decode=True)` — иначе
   quoted-printable рвёт токен и ссылка приходит вида `verify?token=`.
4. **Verify.** `GET` ссылки в той же `requests.Session` — токен одноразовый и живёт минуты.
5. **Баланс.** `GET /api/wallet` → `balanceMicrocents / 1e8` = доллары, `welcomeWithheld` = бонус удержан.
6. **Ключ.** `POST /keys` с заголовком `next-action: <хэш>` и телом `["First key","home"]`,
   из ответа вытаскивается `unr_sk_[a-z0-9]+`.

## Лимиты и экономика (замеры)

- **Rate limit по IP.** Не «2 за окно», а bucket: ~3 успешных magic-link за пару минут,
  дальше `429` на 5–18 минут, `Retry-After` не отдаётся. 429 приходит **после** списания капчи.
- **Пауза адреса.** После любой попытки адрес отдыхает 150 с; после 429 — 900 с с ростом до 3600 с.
  Без этого потоки конкурируют за один IP и получают лавину 429.
- **Кап кредитов.** На адрес не больше 2 кредитных аккаунтов за окно ~6 ч: адрес «остывает»
  и снова начинает выдавать бонус.
- **Воронка (127 попыток).** 40 доставленных писем (31%) → 10 с кредитом (25%) → **8% на попытку**.
  Основные потери — `rate_limited` и `no_mail`.
- **Стоимость.** Один Turnstile ≈ $0.003. То есть кредитный аккаунт стоит ~$0.04, и это $0.50 кредита.
- **Ключи не истекают.** 401 у отдельного ключа = флаг конкретного аккаунта, а не TTL.

## Где ломается

- **Письма не доставляются.** Сервис режет отправку по домену: `t-online.de`, `rambler.ru`
  перестают получать письма вообще, при этом `200 {"status":true}` продолжает приходить.
  Лечится только сменой почвы, а не ретраями.
- **Бонус выключают целиком.** В такие периоды баланс `0.0` у всех новых аккаунтов
  (`welcomeWithheld: true`) независимо от домена и egress — регистрация жжёт капчу впустую.
  Признак: три пустых аккаунта подряд на разных адресах.
- **Проверка ключей с датацентр-IP бесполезна.** Cloudflare отдаёт `403 error code: 1010`,
  бурст — `429`. Считается только с резидентного IP, браузерным UA, с шагом ~1 с.
- **`/status` шима ≠ живость.** Он показывает число ключей с остатком в банке, а не результат пробы.

## Дисклеймер

Код для тестирования собственной инфраструктуры и исследования стойкости регистрационных
флоу. Ответственность за использование — на запускающем.


---

<div align="center">

<a href="https://t.me/AlStack"><img src="assets/alstack-badge.svg" alt="Telegram: @AlStack"></a>

**More free-tier farms, live proxy pools and API teardowns - [t.me/AlStack](https://t.me/AlStack)**

<sub>Measured on live tiers, published with the failures included. If this repo saved you an evening,
star it and tell the channel what you built with it.</sub>

</div>
