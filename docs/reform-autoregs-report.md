# Отчёт: интеграция авторегов с git.reformboss.com/reform (задача 9)

Дата проверки: 2026-12-04. Инстанс: Gitea `git.reformboss.com`, аккаунт
`reform` (~80 публичных репозиториев, канал [@AlStack](https://t.me/AlStack)).

## Клонирование

`https://git.reformboss.com/reform` — это **не репозиторий, а страница
аккаунта**, поэтому `git clone <url>/reform` даёт `remote: Not found.`
Рабочий путь через Gitea API: список репо —
`GET /api/v1/users/reform/repos?per_page=30&page=N`, клон —
`git clone https://git.reformboss.com/reform/<repo>.git`.
Авторизация не требовалась. Глубина клонирования: `--depth 1`,
каталог: `%TEMP%\reform-autoregs`.

Полный список репозиториев включает ~50 инструментов, не связанных с
регистрацией API-ключей (парсеры тем, шимы, IDE, TG-боты). Проверены и
склонированы все репо с авторегом: `jev-decision-hub`, `tokenharbor-autoreg`,
`omnirush-autoreg`, `contextdev-autoreg`, `withruntime-autoreg`,
`unrestricted-autoreg`, `klio-autoreg`, `ulapi-autoreg`, `requesty-autoreg`,
`qwenwork-autoreg`, `vorflux-autoreg`, `chatco-autoreg`, `modeloc-autoreg`,
`inferx-autoreg`, `nbgate-autoreg` (+ просмотр `river-autoreg`,
`composio-autoreg`, `cometapi-autoreg` по описаниям — браузерные/платные цепочки).

## Валидация скриптов

Метод: `py_compile` всех .py каждого репо; затем импорт entry-скриптов в
подпроцессе (критерий: «запускается без ошибок на уровне Python, логика
читаема, результат в файл/stdout»). Ошибки из-за отсутствующих env/файлов
помечены «требует настройки» по условию задачи, а не «невалиден».

**Синтаксических ошибок нет ни в одном файле** (все ~90 .py компилируются).

| репо | entry | импорт | вердикт |
|---|---|---|---|
| jev-decision-hub | `auto_register.py` | OK, stdlib-only | **валиден**; требует IMAP (magic-link) и, для обхода лимита 2 рега/IP/день, прокси-файл. Результат: `keys.txt` + `accounts.jsonl` |
| unrestricted-autoreg | `ur_reg.py` | OK | **валиден**; требует 2captcha (Turnstile) + catch-all IMAP (или VPS c `mail_reader.py`). Результат: JSON в stdout (`result=credit`, `key=unr_sk_*`). `farm.py` — батчер над ним (падает без pool.txt = требует настройки) |
| klio-autoreg | `klio_orchestrator.py` | OK | **валиден**; signup/mail.tm — чистый HTTP, но redeem magic-link — только браузер (`klio_redeem_pw.py`, Playwright + headful Chrome, жёстко прописан путь Chrome). Результат: `pending.jsonl` → `sessions.jsonl` → key в `bank.jsonl` |
| omnirush-autoreg | `omni_reg.py` | OK, stdlib-only | валиден, **не обёрнут**: `auto_approve:false` — аккаунты уходят в ручную модерацию, API-ключ на выходе регистрации не выдаётся (в `omni_accounts.jsonl` только cookies/approval_state). Коммитить в `output_providers.txt` нечего. Требует доработки: дождаться approve → mint key через консольный API |
| tokenharbor-autoreg | `th_pipeline.py` | OK | валиден, **не обёрнут**: это CDP-пайплайн (Chrome :9222 + деплой ключей на VPS через SSH + запись в new-api). Дублирует нативный плагин `tokenharbor`; `th_reg_v2.py` падает на импорте без `TOKENHARBOR_PASSWORD` (env), `th_batch_runner.py` — на жёстком пути. Требует настройки: VPS + Chrome |
| withruntime-autoreg | `wr_reg.py` | OK | валиден, не обёрнут: playwright-ферма (email+code, Google OAuth), `setup_check.py`. Требует настройки |
| contextdev-autoreg | `reg_t3.py` | FileNotFoundError при импорте | требует настройки (файлы пула/прокси по абсолютным путям + playwright) |
| nbgate-autoreg | `nb_farm.py` | KeyError `NB_GMAIL` | требует настройки (Gmail-пул + playwright) |
| ulapi-autoreg | `ul_signup.py` | FileNotFoundError | требует настройки (жёсткие пути пула почты) |
| requesty-autoreg | `rq_keyfarm.py` | FileNotFoundError `/tmp/requesty/keyfarm.log` | требует настройки (жёсткие пути автора, linux) |
| chatco-autoreg | `farm.py` | FileNotFoundError `cap.txt` | требует настройки (нужен капча-файл/Turnstile) |
| qwenwork-autoreg | `farm.py` | OK | валиден, не обёрнут: ключи — JWT сессий + свой OpenAI-шим на localhost, не прямой ключ провайдера. Требует настройки (2captcha + IMAP + shim) |
| modeloc-autoreg | `reg.py` | MISSING_DEP `pyotp` | pip-устанавливаемая зависимость; дальше — GitHub-OAuth пул аккаунтов. Не обёрнут |
| inferx-autoreg | `inferx_autoreg.py` | OK | валиден, не обёрнут: GitHub OAuth через Keycloak — нужен пул GitHub-аккаунтов, а не почта |
| vorflux-autoreg | — | — | **скриптов нет** (только README.md + SKILL.md) |

## Что интегрировано в reghub

Адаптеры (обёртки, скрипты не переписаны):

* `reghub/providers/reform_jev.py` — slug `reform_jev`, джава-адаптер:
  scratch-копия `auto_register.py`, env `JEV_IMAP_*`/`JEV_PROXIES_FILE` из
  конфига reghub, пул прокси одной строкой, новая строка `keys.txt` →
  `Account`, ключ в `output_providers.txt` (`reform_jev|n|key`).
* `reghub/providers/reform_ur.py` — `ur_reg.py "addr:pass" <proxy>` как
  подпроцесс, stdout-JSON → валидация `result=credit` + `unr_sk_*`.
* `reghub/providers/reform_klio.py` — фаза 1 `klio_orchestrator.py 1 …` (HTTP,
  через egress-прокси reghub), фаза 2 — браузерный redeem под explicit-оптином
  `REFORM_KLIO_BROWSER=1`, фаза 3 — `phase2()` оркестратора (workspace+key mint).
* Общая механика: `reghub/providers/reform_common.py` (scratch-изоляция на
  попытку, запуск, маппинг таймаутов, живой gate через `ReformScriptMeta`).

Регистрация в каталоге: discovery `reghub/providers/registry.py` подхватывает
модули сам; добавлены секции `[providers.reform_*] enabled = true` в
`backend/config.toml`, переменные в `.env.example`, слаг в
`tests/test_provider_contract.py` + новый тест
`test_reform_wrappers_are_seeded_enabled_and_gated_honestly`
(`tests/test_api.py`). Все 229 тестов зелёные.

Состояние на странице Providers сейчас (без внешних сервисов):
`enabled: true`, `prepared: false` с честной причиной —
«signup is blocked: autoreg script needs an IMAP mailbox / catch-all mailbox /
real browser». С заполненными `REFORM_JEV_IMAP_*` и `REFORM_UR_MAILBOX`+
`TWOCAPTCHA_KEY` в `.env` эти два провайдера становятся `prepared: true`
(проверено); `reform_klio` требует ещё и машины с Chrome+Playwright.

## Что доделать вручную

1. `.env`: IMAP-ящик (Gmail app-password с включённым IMAP или catch-all домен)
   для `reform_jev`; catch-all + `TWOCAPTCHA_KEY` для `reform_ur`;
   Chrome+`pip install playwright` и `REFORM_KLIO_BROWSER=1` для `reform_klio`.
2. Реальные прогоны `register.py 1 --provider=reform_jev` с живым IMAP —
   единственная оставшаяся непроверенной часть цепочки (в этом окружении
   внешних ящиков нет; сами скрипты на импортах/парсинге результатов проверены).
3. `omnirush-autoreg`: дописать mint ключей после human-approval (вне объёма
   обёртки). `tokenharbor-autoreg` осознанно не интегрирован — дублирует
   штатный `tokenharbor` и тянет VPS/CDP-инфраструктуру.
4. Обновление vendored-скриптов: пере-клон + копирование по `autoregs/SOURCE.md`
   (коммиты: jev `a141bf2`, klio `f78a310`, unrestricted `1ab29d0`).
