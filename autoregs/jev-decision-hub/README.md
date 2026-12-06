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

# JEV Decision Hub — бесплатный decision-layer для твоих агентов

[![jev](https://img.shields.io/badge/model-jev--1.13-7c47ff)](https://jev-ai.pro)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Jev** (TypeSafe AI, System One) — это НЕ чат-модель. Это decision-модель: отправляешь
`state` (текст/JSON) + типизированные вопросы — получаешь готовые решения с
откалиброванными вероятностями за ~0.3 секунды. Без промпт-инжиниринга, без парсинга
JSON из простыни текста, без стриминга.

```
LLM генерирует → Агент исполняет → JEV решает
```

Формула из [тредa Arindam Majumder](https://x.com/arindam_1729/status/2106750207254032411),
который собрал 16k+ просмотров: самое интересное — не сам Jev, а роль decision-слоя
внутри агентных систем.

---

## Зачем это юзать

| Задача | Как решает Jev | Почему не LLM |
|---|---|---|
| **Модерация/спам-фильтр** | `noul` — вероятность что пост спам (0-1) | LLM на каждый пост = дорого и медленно; Jev = 1 кредит (~$0.00002) и 300мс |
| **Роутинг задач на модели** | `choice` — какая модель/агент обработает таск | Калиброванные вероятности вместо галлюцинаций |
| **Трейдинг-сигналы** | `choice` buy/sell/wait по состоянию рынка | Детерминированный типизированный ответ |
| **Супервизор кодинг-агентов** | continue / retry / verify / stop | Решение с confidence-порогом, можно тестить |
| **Триаж тикетов/лидов** | score злости, choice отдела, noul churn-риска | 20 вопросов на один state одним вызовом |
| **Компрессия контекста** | какие куски памяти агента ещё полезны | Дешевле чем прогонять контекст через чат-модель |
| **Фильтр браузера/автоматизации** | следующее действие агента | Латентность 70-500мс вместо секунд |
| **Code review-гейты** | проходит ли дифф критерии | Да/нет с вероятностью, а не «возможно» |

Три примитива вопросов:
- **noul** — вероятность true/false (0-1)
- **choice** — выбор из 2-24 вариантов + полное распределение вероятностей
- **score** — оценка по шкале 2-10 уровней + confidence

## Бесплатный доступ

1. Зайди на [jev-ai.pro](https://jev-ai.pro) → Login → magic-link на почту (без пароля и капчи)
2. Welcome-бонус: **20 бесплатных кредитов**
3. Daily check-in: **+1...3 кредита каждый день** (стрик-система, кредиты живут 30 дней)
4. Settings → API Keys → создать ключ (`sk_jev-ai_...`, показывается один раз)
5. 1 кредит = 1 успешный вызов. Неудачные запросы не тарифицируются.

Официальные платные маршруты (та же модель): `api.typesafe.ai` ($0.042/MTok input,
output бесплатно), OpenRouter `typesafe/jev-1.13`, Vercel AI Gateway `typesafe-ai/jev`,
Cloudflare Workers AI `typesafe/jev`.

## Быстрый старт — 3 команды

```bash
git clone https://git.reformboss.com/reform/jev-decision-hub && cd jev-decision-hub

# 1. настрой свой IMAP-ящик (Gmail app password или свой домен)
cp config.example.json config.json   # и впиши imap_host / imap_user / imap_pass

# 2. авторег: нафармить бесплатных ключей (magic-link, БЕЗ капчи и пароля)
python auto_register.py reg 5        # ключи сами пишутся в keys.txt

# 3. юзай
python jev_client.py run '{"state":"текст","questions":{"q":{"type":"noul","instructions":"вопрос?"}}}'
python dashboard.py                  # веб-панель http://localhost:8590
```

### Авторег — как это работает

`auto_register.py` регистрирует аккаунты через magic-link (сайт не требует ни пароля, ни капчи):
1. `POST /api/auth/magic-link` на твой ящик (режим **alias**: `user+tag@domain` для Gmail/Outlook, или **catchall**: `random@твойдомен.com`)
2. читает ссылку из письма по IMAP (токен живёт 15 минут)
3. заходит по ссылке, создаёт API-ключ, пишет его в `keys.txt` + `accounts.jsonl`

| Команда | Что делает |
|---|---|
| `python auto_register.py reg 5` | 5 новых аккаунтов + ключей |
| `python auto_register.py checkin` | daily check-in по всем аккаунтам (+1-3 кредита каждому) |
| `python auto_register.py status` | все аккаунты, ключи, суммарные кредиты |
| `python auto_register.py daily` | checkin + 2 новых реги — ставь в cron/планировщик |

**Прокси (важно для welcome-бонуса):** welcome-20 дают только ~2 аккам в день с одного IP. Положи свои http-прокси в `proxies.txt` (построчно `http://ip:port`) и укажи его в `config.json` → `"proxies_file": "proxies.txt"`. Каждая регистрация пойдёт через свежий живой прокси (мёртвые скрипт отсеивает сам) и получит свои welcome-20.

Gmail: включи IMAP и сделай app password (Google Account → Security → 2-Step Verification → App passwords).
`config.json` в .gitignore — твои креды не закоммитятся.

### Экономика кредитов (честно)

- Welcome-бонус **20 кредитов**: выдаётся примерно первым **2 аккаунтам в день с одного IP** (дальше 0 — антифрод)
- Daily check-in: **+1...3 кредита в день на каждый аккаунт** (стрик-система, кредиты живут 30 дней)
- 1 кредит = 1 успешное решение; failed-запросы не биллятся
- Держи пул из 10-30 аккаунтов через `daily` в cron → стабильные ~20-60 кредитов/день бесплатно

## Юз клиента

```python
from jev_client import decide

r = decide(
    state="Post text: 'Продаю аккаунты, дешево, писать в лс' (акк создан 2 дня назад, 0 постов)",
    questions={
        "spam":   {"type": "noul", "instructions": "Is this post spam?"},
        "action": {"type": "choice", "instructions": "Moderation action",
                   "criteria": {"ban": "ban user", "delete": "delete post", "keep": "leave"}},
    })
print(r["answers"]["spam"]["noul"])        # 0.95
print(r["answers"]["action"]["choice"])    # "ban"
```

`decide()` сам ротирует ключи из `keys.txt`: 402/401 на одном — переключается на следующий. 522/5xx/таймауты ретраятся сами.

## Raw API — один curl, без библиотек

```bash
curl -X POST "https://jev-ai.pro/api/v1/systemone" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $JEV_KEY" \
  -d '{
    "model": "jev-latest",
    "state": "Сообщение в чате: ПРОДАМ БАЗУ Email 500M записей, оплата крипта, писать в лс @spamking",
    "questions": {
      "spam":   {"type": "noul", "instructions": "Is this spam?"},
      "action": {"type": "choice", "instructions": "Moderation action",
                 "criteria": {"ban": "ban user", "delete": "remove message", "keep": "leave"}}
    }
  }'
```

Ответ (реальный, 0.58s):

```json
{"model": "jev-1.13.0",
 "answers": {
   "spam":   {"type": "noul", "noul": 0.98},
   "action": {"type": "choice", "choice": "delete", "confidence": 0.37,
              "probabilities": {"ban": 0.42, "delete": 0.58, "keep": 0}}},
 "usage": {"input_tokens": 395, "output_tokens": 54}}
```

Типы вопросов: `noul` (да/нет 0-1), `choice` (до 24 вариантов, dict критериев), `score` (шкала, массив уровней в `criteria`). До 20 вопросов на один state. Ошибки 4xx/5xx не биллятся.

## Дашборд

`dashboard.py` — zero-dependency (stdlib) веб-панель:
- вставляешь токен в поле (хранится только в памяти процесса)
- список доступных моделей с их тарификацией
- тестовый вызов с таймером латентности
- пул-режим: несколько ключей, суммарный баланс вызовов

## Примеры (examples/)

| Файл | Что делает |
|---|---|
| `spam_moderation.py` | Фильтр постов/сообщений: spam-score + действие с порогами |
| `model_router.py` | Роутер задач: какая модель (cheap/smart/vision) обработает запрос |
| `trade_signal.py` | Buy/sell/wait по снапшоту рынка с confidence-гейтом |
| `agent_foreman.py` | Супервизор агента: continue/retry/verify/stop после каждого шага |

## Экосистема — 10 реп из треда

1. [browser-use/jev-ultrafast](https://github.com/browser-use/jev-ultrafast) (~16.6k⭐) — Jev выбирает следующее действие браузера без дорогого LLM-вызова
2. [tamaratran/fast-jev-compaction](https://github.com/tamaratran/fast-jev-compaction) (~6.5k⭐) — компрессия контекста: что оставить, что выбросить
3. [TheoLeeCJ/SemIf-OpenJev](https://github.com/TheoLeeCJ/SemIf-OpenJev) (~4k⭐) — open-source локальная реализация Jev-style решений
4. [jarrodwatts/jev-trader](https://github.com/jarrodwatts/jev-trader) (~2.1k⭐) — realtime трейдинг-луп buy/sell/wait
5. [kerpopule/hermes-jev-skills](https://github.com/kerpopule/hermes-jev-skills) (~670⭐) — роутинг/память/компакция/выбор скиллов
6. [devagrawal09/jev-review](https://github.com/devagrawal09/jev-review) (~570⭐) — code review решениями вместо мега-промпта
7. [thruwire/foreman](https://github.com/thruwire/foreman) (~520⭐) — супервизор кодинг-агентов
8. [superagents-lab/jev-search](https://github.com/superagents-lab/jev-search) (~400⭐) — где и как искать следующему шагу агента
9. [droidrun/mobile-jev](https://github.com/droidrun/mobile-jev) (~350⭐) — следующие действия Android-агентов
10. [gargpratyush/jev-router](https://github.com/gargpratyush/jev-router) (~340⭐) — роутинг тасков на нужную модель

## API-шпаргалка

```
POST https://jev-ai.pro/api/v1/systemone
Authorization: Bearer sk_jev-ai_...
{"model":"jev-latest","state":"...","questions":{"<id>":{"type":"noul|choice|score","instructions":"...","criteria":...}}}
```

- `GET /api/v1/models/` — список моделей (не тарифицируется)
- Лимиты: 20 вопросов/вызов, 32k токенов контекста, 10k решений/день на ключ
- Ответ: `answers.<id>` + `probabilities` + `confidence` + `usage`
- Ошибки: 401 ключ, 402 нет кредитов, 422 oversized input (не биллится), 429 rate limit

## Лицензия

MIT. Репо self-contained: нужен только Python 3.9+ (stdlib), никаких зависимостей.

---
👻 [**иишко**](https://t.me/AlStack) — каталоги халявы, AI-тулзов и абюза


---

<div align="center">

<a href="https://t.me/AlStack"><img src="assets/alstack-badge.svg" alt="Telegram: @AlStack"></a>

**More free-tier farms, live proxy pools and API teardowns - [t.me/AlStack](https://t.me/AlStack)**

<sub>Measured on live tiers, published with the failures included. If this repo saved you an evening,
star it and tell the channel what you built with it.</sub>

</div>
