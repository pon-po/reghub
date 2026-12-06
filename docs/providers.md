# providers.md

Аудит провайдеров под задачу: **бесплатный DeepSeek V4.1 Flash 1017 → авторегистратор → 100+ аккаунтов**.

Снимок данных: 2026-11-20 14:35 UTC (каталоги free-tier), no-card список — 2026-11-13, OpenRouter API — 477 моделей, 15 с ценой 0/0.

---

## 0. Целевая модель — факты

`DeepSeek V4.1 Flash 1017`: 552B MoE, 8B active на входе / 16B на выходе, 1M контекст, AA index 39.5, снапшот 17.10.2026, архитектура CED, нативное понимание изображений, tool calling, reasoning none/low/high.

На OpenRouter: `$0.036 / $0.50` за 1M. **Бесплатного `:free` варианта этой модели на OpenRouter нет и не будет** — это флагман линии.

---

## 1. TIER S — единственные реальные цели

Кто отдаёт именно `deepseek-v4.1-flash` за ноль и регистрируется без карты.

### Без карты — рабочий пул

| Провайдер | Model ID | Base URL | Лимит (по аккаунту) | Карта | Вердикт |
|---|---|---|---|---|---|
| **UnoRouter** | `deepseek-v4.1-flash:free` | `https://api.unorouter.com/v1` | 1M ctx, shared capacity, per-model cap | **нет** | **P1.** 86 free-роутов на один акк: Flash, GLM 5.3 Flash, Gemini 3.6 Flash, Nemotron 3 Ultra, Qwen 3.5 397B, MiniMax M2.5 |
| **Token Harbor** | `deepseek-v4.1-flash:free` | `https://api.tokenharbor.ai/v1` | **60 req/min, 1800 req/hour** на аккаунт (100/min, 3000/hour на IP), окно 7 дней | **нет** | **P2. Лучшая пропускная на акк.** Требует opt-in в data terms |
| **OrcaRouter** | `deepseek/deepseek-v4.1-flash-free` | `https://api.orcarouter.ai/v1` | free tier, значения в консоли | не заявлено | **P3.** 14 free-моделей, BYOK без наценки |
| **OpenCode Zen** | `deepseek-v4.1-flash-free` | `https://opencode.ai/zen/v1` | «limited time», промпты могут идти в обучение | не заявлено | **P4.** 11 free-моделей: LongCat-2.5, Nemotron 3.5 Lightning, Hy4 Flash |
| **Routeway** | DeepSeek V4.1 Flash (free) | `https://api.routeway.ai/v1` | **5 RPM, 200 req/день**, Starter free, общая очередь | **нет** | **P5.** Малый дневной кап, но чистая регистрация по email и самый стабильный free-роут |

### С картой — но объём больше, чем у всего пула вместе

| Провайдер | Model ID | Что дают | Карта |
|---|---|---|---|
| **Experiential Labs** | DeepSeek V4.1 Flash 1017 | **1M входных + 1M выходных токенов в день** на free-модель, 10 RPM / 250K TPM, сброс 00:00 UTC | да |
| **Sail Research** | DeepSeek V4.1 Flash 1017 | $5 кредитов каждый месяц | да |

**Вывод:** без карты — пять провайдеров, распределение по пропускной: Token Harbor 35%, UnoRouter 35%, OrcaRouter 15%, Zen 10%, Routeway 5%. Поровну не надо: у Token Harbor на аккаунт 1800 req/hour, у Routeway 200 req/day — разница в 200 раз.

---

## 2. TIER A — не Flash, но сильный второй пул

Нужны как fallback и как «ещё модели на тот же ключ». Все без карты.

| Провайдер | Free-модели | Лимит | Зачем в схеме |
|---|---|---|---|
| **OpenRouter** | 15: Nemotron 3 Ultra / 3.5 Super VL / 3.5 Lightning / 3 Nano Omni, Ling 3.2 Flash, ERNIE-5.5-Flash-Preview, LFM3-1.7B, Particle-1, Flint, Dots3-Note, Gemma 4 26B/31B, Lyria 3 Pro/Clip, `openrouter/free` | 50 req/день, 1000 после разового $10, 20 rpm | Резерв. `openrouter/free` — рандомный роутер по free-пулу |
| **NVIDIA Build** | 19, вкл. GLM 5.3 Flash | free, прототипирование | Второй по объёму free-каталог |
| **Cloudflare Workers AI** | 31, вкл. Qwen 3.8 27B | 10 000 Neurons/день | Дневной лимит без карты вообще |
| **Gemini AI Studio** | Gemini 4 Hydrogen, 3.8/3.6 Flash, 3.5/3.1 Flash-Lite, 3 Flash Preview, 2.5 Pro/Flash/Flash-Lite, Gemma 4 | суточный сброс 00:00 PT, пер-проект | Много ключей на один Google-акк через проекты |
| **Groq** | 4: gpt-oss-120b, gpt-oss-20b, Qwen 3.8 27B | 30 rpm, 1K req/день, 200K ток/день | Скорость + бесплатность, стабильный |
| **Z.ai** | GLM-4.7-Flash, GLM-4.5-Flash, GLM-4.6V-Flash — input и output 0 | постоянно | Лучший «вечный» free-tier без лимита в токенах |
| **Nous Portal** | 5 free, вкл. Step 3.7 Flash, Qwen4 Max, LongCat 2.5, Hy4 Flash | стандартные rate-limits | $0-план, но **карта требуется** (Stripe, списание $0) |
| **Cohere** | 11 моделей, trial key | 1000 вызовов/мес | Скучно, но живёт годами |
| **llm7** | Mistral Nemo, Codestral, GPT-OSS 20B | 1 req/s, 60/min, 250/hour, **100K токенов/24ч** | Ключ-токен из `dash.llm7.io`, карты нет |
| **pollinations** | GPT-OSS 20B, Mistral Large 3, Kimi K2.6, GLM 5.3 Flash | бесплатные запросы за Quest Pollen из дашборда | **Анонимный доступ убран — ключ обязателен**, карты нет |
| **AI Horde** | краудсорс: Llama, Mistral и др. | анонимно без ключа, низкий приоритет | Резерв, когда всё легло |
| **SambaNova** | Llama / Qwen / DeepSeek | rate-limited free | Резерв |
| **Scaleway** | 1M токенов + 60 мин Whisper | разово | Одноразовый бёрст |
| **Together AI** | 98 моделей по нулевой цене (выборочно) | без общего триала | Каталог большой, реально free — единицы |

---

## 3. TIER B — стартовый баланс, карта не нужна

Хороши для бёрста, плохи для долгой схемы: баланс кончается.

| Провайдер | Что дают | Срок |
|---|---|---|
| AI21 Labs | $10 | 7 дней |
| Exa | $10/мес + $10 на старте | ежемесячно |
| Inference.net | $5 | не указан |
| Deepgram | $200 (STT/TTS) | не указан |
| AssemblyAI | $50 (STT) | не указан |
| nebius | $1 | не указан |
| hyperbolic | $1 | не указан |
| requesty | $1 | не указан |
| fireworks | $1 | не указан |
| novita | $0.5–1 | не указан |
| Poixe AI | кредит на старте | не указан |
| bytez | 100 req/день | постоянно |
| ChatAnywhere | GPT-4o-mini / 3.5 | 30–60 req/день |
| Kiro (AWS) | 50 кредитов/мес | ежемесячно |
| Amazon Q | лимит агентных запросов/мес | ежемесячно |
| Kilo Code | free-роутинг без кредита | постоянно |
| Voyage AI | 200M токенов эмбеддингов | разово |
| Tavily | 1000 кредитов/мес | ежемесячно |
| Firecrawl | 1000 кредитов/мес | ежемесячно |
| Serper | 2500 поисков | разово |

---

## 4. TIER C — relay, регистрации нет

Это **не провайдеры в смысле авторегистратора**. У них base_url + общий ключ, аккаунт не создаётся. Для них нужен пул ключей и ротация, а не email-фабрика. Смешивать с Tier S в одном списке — ошибка архитектуры.

Api.airforce · Naga AI · Naga.ac · Electron Hub · uncloseai · Dahl · LiteRouter · ChatAnywhere · Freebuff · ZeroLimitAI · Zylo API · TokenReply · NavyAI · NaraRouter · Routeway · runcrate · Mixlayer · MegaNova AI · Helyx AI · Logfare · OpenVecta · onomeo · openadapter · Openference · Openference API · OfoxAI · Auriko · BazaarLink · bluesminds · Charm Hyper · Chat Oripe · DXNT / DX Token · dgrid · Free.ai · FreeInference · FreeModel.dev · FreeTheAi · Grokified · hcnsec · LLM.Kiwi · Lyceum · SeekAi · Speka AI · Yolo-Auto · xKiro · Arena (Free) · AnyAPI AI · ainetcafe

**Правило:** проверять одним запросом. Жив → в пул ключей. 401/402/429 стабильно → забыть.

---

## 5. TIER D — только веб-сессия, ключа не существует

Другой стек: браузерная автоматизация + антидетект, cookie, а не API-ключ.

DuckDuckGo AI Chat · HuggingChat · t3.chat · Muse Spark Web (Meta AI) · Tencent Yuanbao · ZenMux Free (Web) · TinyCMS Web · notrack-web · Freebuff · veoaifree-web · Cloudflare AI Playground

Не в первой волне. Каждый — отдельный парсер, отдельный набор обходов.

---

## 6. TIER E — карта обязательна или CN-номер. Не начинать с них

### Карта
| Провайдер | Условие |
|---|---|
| **Cerebras** | $5/30 дней, но API не активируется без верифицированной карты |
| **Mistral** | free-план есть, API-ключи только после активации биллинга |
| **Modal** | $30/мес, карта на файле |
| **Vercel AI Gateway** | карта нужна даже для моделей по $0 |
| baseten | $30, карта часто требуется |
| Azure / Google Cloud | $200 / $300, карта |

### Китайский кластер — нужен CN-номер или CN-ID
Baidu (ERNIE) · Tencent (Hunyuan) · Tencent AI Studio · Doubao (ByteDance) · iFlytek / SparkDesk · SiliconFlow · ModelScope · SenseNova · StepFun · LongCat · Baichuan · InternLM

Модели хорошие, регистрация за 100 акков = 100 симок. Отложить.

---

## 7. TIER F — мусор или нерелевантно

`comfyui` · `SD WebUI` · `SearXNG` · `MNN AI` · `LLM Gateway` (self-host) · `dify` · `Magnific` (апскейл) · `Void AI` · `hetzner` (free-квоты не заявлены) · `360ai` (только веб-чат) · `coze` · `Qoder` · `poolside` (free-tier урезан) · `NLP Cloud` (слабый триал) · `Mixedbread` / `nomic` / `Jina AI` (эмбеддинги, не чат) · `Speechmatics` (STT)

Проверять нет смысла. Трата времени.

---

## 8. Ловушки, на которых легко потерять время

1. **Hugging Face.** Каталог пишет «free tier» на `deepseek-ai/DeepSeek-V4.1-Flash-1017`, но у бесплатного аккаунта месячных кредитов на Inference Providers **нет вообще**; $2/мес только с PRO. «Бесплатно» = пока не кончился промо-кредит. Не строить на HF массовые акки.
2. **OpenRouter.** 15 free-моделей — есть. V4.1 Flash среди них — нет. $10 разово поднимает лимит с 50 до 1000 req/день, но модель всё равно платная.
3. **OpenCode Zen.** `-free` суффикс = «на ограниченное время», промпты могут уходить в обучение. Технически бесплатно, по факту — не для чувствительных данных.
4. **Token Harbor.** Opt-in в data terms обязателен, окно 7 дней скользящее. Аккаунт живёт как конвейер, а не как запас.
5. **Shared capacity у UnoRouter.** Per-model лимит общий на всех: 100 акков на одном IP/ASN дадут 429 быстрее, чем 100 акков в разных подсетях. Прокси-пул важнее количества почт.

---

## 9. Порядок работы (рекомендация)

1. **UnoRouter** — 1 акк руками, проверить `deepseek-v4.1-flash:free` живым запросом, замерить per-model cap. Только потом автоматизация.
2. **OrcaRouter** — 1 акк, тот же запрос, `deepseek/deepseek-v4.1-flash-free`.
3. **Token Harbor** — 1 акк, `:free`, посмотреть, что реально отдаёт за окно 7 дней.
4. **OpenCode Zen** — 1 акк, `deepseek-v4.1-flash-free`.
5. Если хоть один из четырёх отдаёт стабильно — масштабировать его, а не размазывать на 160.
6. Второй пул (Tier A) поднимать параллельно, но как резерв — на случай, когда free-роут у Ziel'а схлопнется.

**Целевая пропорция:** 4 провайдера × 25 акков. Не 1 провайдер × 100 — там один бан-вейв сносит всё.

---

## 10. Что проверять на живом пробе (по каждому из Tier S/C)

- `POST /v1/chat/completions` с `max_tokens: 1` → код 200 / 401 / 402 / 429.
- Заголовки `x-ratelimit-remaining-*` — где их отдают, там лимит видно без гадания.
- Точный `model` ID — у всех четырёх он написан по-разному, копировать из таблицы, не угадывать.
- Наличие `tools` в ответе — Flash умеет tool calling, но free-роут может его резать.
- Время до первого токена и поведение на 1M контексте — free-роуты часто обрезают ctx молча.

---

## 11. Провайдеры «на прогреве» — найдены 2026-11-20

Это те, кто раздаёт免费 чтобы набрать базу: новые домены, лимиты не задекларированы, щедрость выше рынка. Именно они дают лучший ROI на авторегистрацию — пока не прогрелись.

### Сильные, без карты

| Провайдер | Что дают | Лимит | Замечание |
|---|---|---|---|
| **AIHubMix** | 100 req/день и **1M токенов/день** на аккаунт; free-роуты Coding GLM 5.3 Flash, Coding Kimi K3, Coding MiniMax M3 | 5 RPM на `*-free` | email, без карты. Один из лучших ratio лимит/цена |
| **Regolo.ai** | **1M токенов/день**, триал 30 дней | 30 дней | GPT-OSS 120B, Qwen3.8 27B, Gemma 4 31B, GLM-5.2 |
| **IteraCompute** | **30M токенов/мес** на Qwen3.8-27B | до **24.11.2026 00:00 PT** | Дедлайн через 4 дня — брать сразу |
| **Kilo AI Gateway** | 200 req/hour **на IP**, анонимный доступ разрешён | без карты | Nemotron 3.5 Lightning, Dots3-Note, Reflection Beam 1.0 |
| **OVH AI Endpoints** | **2 RPM анонимно, без ключа вообще**, free beta | beta | GPT-OSS 120B, BGE-M3, Qwen2.5 VL 72B |
| **MegaNova AI** | 50–500 free-запросов/день по модели | 20–200 RPM | Manta Pro/Flash/Mini, Mistral Small 3.2 |
| **LLMTR** | пер-модельный дневной лимит, до **200K токенов/день** на превью | первые 24ч аккаунта урезаны | Nemotron 3 Ultra 550B, Nemotron 3.5 Super VL |
| **Zro (MoonMath)** | дневной сброс, **DeepSeek V4.1 Flash** + GLM-5.3 Flash | сумма не публикуется | email |
| **GonkaRouter** | 1M бесплатных токенов новому | разово | GLM-5.3 Flash, DeepSeek V4 Flash, MiniMax M2.7 |
| **OpenTyphoon** | 5 req/s, **200 RPM** | без дневного капа | Typhoon 2.5 30B |
| **Inception Labs** | **100M токенов** разово | one-time | Mercury 3 / 2.5 / 2 |
| **NovAI** | $2 welcome | разово | GLM-4.7 / 4.6V / 4.1V Flash |
| **Vectoree** | $5 после логина через CLI | разово | Vectoree Auto |
| **Grokified** | $5 | разово | Grok 4.7, grok-4.6, grok-4.3 |
| **Kiosapi.id** | 50 req/день, 5 RPM | сброс 07:00 WIB | GLM 4.7 Flash, Qwen3 30B |
| **SimpleLLM** | free-tier по аккаунту, лимиты в `GET /v1/rate-limit` | не публикуются | Llama 3.1 8B Free, Gemma E4B Free |
| **Aion Labs** | дневной кредитный allowance | сумма не публикуется | Aion 2.0 / 3.0 Mini / 3.5 Mini |
| **Dahl Inference** | free-роуты | не публикуются | GLM-5.3 Flash, MiniMax M2.7, DeepSeek V4 Flash |
| **FreeInference** | «generous quota», 429 при превышении | без публичного капа | GLM-5.3 Flash, DeepSeek V4 Flash, MiniMax M3 |
| **BazaarLink** | 60 units/день (120 с кредитом), 10 RPM | сброс 00:00 UTC | Qwen3.7 Flash, Nemotron 3.5 Lightning, **DeepSeek V4 Flash free**, Glyph Cluster (stealth) |
| **Arli AI** | ~5 запросов / 2 дня | слабо | Qwen3.5 27B Derestricted |

### С картой, но объём большой

| Провайдер | Что дают |
|---|---|
| **Experiential Labs** | 1M вход + 1M выход токенов/день, вкл. DeepSeek V4.1 Flash 1017, 10 RPM / 250K TPM |
| **Sail Research** | $5/мес, вкл. DeepSeek V4.1 Flash 1017, Kimi K3, GLM 5.3 |
| IBM watsonx Lite | 300K токенов/мес + 20 CUH |
| Tencent Cloud TokenHub | 1M токенов на модель, разово на аккаунт, промо до 31.12.2026 |

### С телефоном (SMS), без карты
Gonka Broker (месячный грант после SMS) · Moark / Gitee AI (100 вызовов/день) · Hyperbolic ($1 после верификации) · Sarvam AI (INR 100)

---

## 12. Как вычислять прогрев — признаки

1. **Кодовые имена вместо названий моделей.** Crouton Alpha, Pulse Alpha, Tidepool Alpha, Iceman, Jev 1.13, Beam 1.0, Big Pickle, Manta Pro, Mindshub Air, Glyph Cluster, Keli / Kiri / Heri (OrcaRouter, 20.11). Это лаборатории тестируют нерелизнутое и платят трафиком за фидбек — самый жирный free-роут, который вообще бывает.
2. **Залив `:free` с последующим снятием.** `deepseek-v4.1-flash-1017:free` на UnoRouter появился 08.11 и снят 20.11 — 12 дней. Остался алиас `deepseek-v4.1-flash:free`.
3. **«Сумма не публикуется».** Aion, Zro, LLMTR, SimpleLLM, FreeInference — сначала щедро, через месяц урежут. Ловить в первые 2 недели.
4. **Рефералка $10/$10.** Novita — рост через инфлюенсеров, значит приток капитала и агрессивный free-tier.
5. **Промо с датой.** IteraCompute до 24.11, Tencent TokenHub до 31.12 — дедлайн = прогрев.
6. **Новый домен + слово beta + ни одного числа в доках.** Если лимиты не написаны — они высокие. Пока не написаны.

---

## 13. Churn — главный риск, не лимиты

**155 эндпоинтов снято за 14 дней** (снимок 20.11). За тот же период добавлено 94. То есть free-поле перетряхивается примерно на треть за две недели.

Что это значит для 100+ акков:

- Аккаунт — расходник, а не актив. Планируй ротацию, а не «наделал и забыл».
- Один провайдер, 100 акков — гарантированный обрыв в момент, когда он снимет free-роут. UnoRouter снял 30+ роутов одним днём (20.11).
- Держи минимум три живых пула одновременно. Пропорция 4 провайдера × 25 акков, и пересборка раз в 1–2 недели.
- Триггер на снятие: `/new` показывает модель в блоке **No longer free** → сразу переключай трафик, не жди 429.

---

## 14. Исправления к предыдущей версии этого файла

| Что было | Что на самом деле |
|---|---|
| Nous Portal — без карты | **карта требуется** (Stripe, списание $0) |
| Pollinations — без ключа | анонимный доступ убран, **ключ обязателен** |
| Ollama Cloud — free-tier | бесплатных месячных кредитов нет, free только `beam:cloud` |
| Hetzner — не заявлено | **карта требуется**, free пока API в экспериментальной фазе |
| llm7 — публичный ключ `unused` | токен из `dash.llm7.io`, 100K токенов/24ч |
| UnoRouter — `deepseek-v4.1-flash-1017:free` | снят 20.11, использовать `deepseek-v4.1-flash:free` |
| Mistral — карта | карта + телефонная проверка |