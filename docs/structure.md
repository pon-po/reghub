# Структура проекта (после рефакторинга v2)

Карта «старый путь → новый путь». Контракты из `AUDIT.md` §10 не менялись:
URL `/api/*`, форматы `output*.txt` / `credentials.txt`, коды выхода движка,
SSE-кадры, относительные пути `reghub` и `os.chdir(ROOT)`.

## Frontend (`frontend/src`)

| старый путь | новый путь |
|---|---|
| `src/App.tsx` | `src/app/App.tsx` |
| — (было в `main.tsx`) | `src/app/providers.tsx` — композиция Appearance/I18n/Toast |
| — (было внутри `Workspace`) | `src/app/router.tsx` — переключатель страниц `PageContent` |
| `src/lib/api.ts` | `src/shared/lib/api.ts` |
| `src/lib/i18n.tsx` | `src/shared/lib/i18n.tsx` (плоские ключи не менялись) |
| `src/lib/useTaskStream.ts` | `src/shared/lib/useTaskStream.ts` |
| `src/lib/router.ts` | `src/shared/lib/router.ts` (логика не менялась) |
| `src/lib/appearance.tsx` | `src/shared/lib/appearance.tsx` |
| `src/lib/utils.ts` | `src/shared/lib/utils.ts` |
| `src/lib/reasons.ts` | `src/shared/lib/reasons.ts` |
| `src/components/ui/*` | `src/shared/ui/*` |
| — (типы были в `lib/api.ts`) | `src/shared/types/index.ts`; `api.ts` их реэкспортирует |
| — | `src/shared/config/app.ts` — ключи localStorage, интервалы опроса |
| `src/pages/Login.tsx` | `src/features/auth/pages/Login.tsx` |
| `src/components/ProtectedRoute.tsx` | `src/features/auth/components/ProtectedRoute.tsx` |
| — | `src/features/auth/hooks/useAuth.ts` |
| `src/pages/Landing.tsx` | `src/features/landing/pages/Landing.tsx` |
| `src/components/NodeNetwork.tsx` | `src/features/landing/components/NodeNetwork.tsx` |
| `src/pages/Dashboard.tsx` | `src/features/dashboard/pages/Dashboard.tsx` |
| `src/components/dashboard/widgets.tsx` | `src/features/dashboard/components/widgets.tsx` |
| `src/pages/Queue.tsx` | `src/features/queue/pages/Queue.tsx` |
| `src/pages/Console.tsx` | `src/features/console/pages/Console.tsx` |
| `src/pages/Accounts.tsx` | `src/features/accounts/pages/Accounts.tsx` |
| `src/pages/Providers.tsx` | `src/features/providers/pages/Providers.tsx` |
| `src/components/provider-warning.tsx` | `src/features/providers/components/provider-warning.tsx` |
| `src/pages/Proxies.tsx` | `src/features/proxies/pages/Proxies.tsx` |
| `src/pages/Logs.tsx` | `src/features/logs/pages/Logs.tsx` |
| `src/pages/Settings.tsx` | `src/features/settings/pages/Settings.tsx` |
| `src/pages/Onboarding.tsx` | `src/features/onboarding/pages/Onboarding.tsx` |
| `src/components/layout/*` | без изменений: `src/components/layout/*` |
| `src/components/console/Console.tsx` | без изменений (общий рендер строк) |
| `src/components/tasks/StopButton.tsx` | без изменений |

Старые пути удалены, реэкспортов-обёрток нет: единственный «старый» импорт,
который остался, — реэкспорт типов из `shared/lib/api.ts` (чтобы фичи не
дублировали импорт типов и клиента).

## Backend (`backend/app`)

| старый путь | новый путь |
|---|---|
| `api/auth.py: get_current_user/unauthorized/COOKIE` | `api/deps.py`; `api/auth.py` реэкспортирует их для обратной совместимости |
| `main.py` — `Depends(auth.get_current_user)` | `Depends(deps.get_current_user)` |
| остальные `api/*`, `core/*`, `models.py`, `services/*`, `worker/*` | без изменений (URL-контракт и сервисы не дробились) |

## reghub

| старый путь | новый путь |
|---|---|
| `reghub/legacy_selenium.py` | удалён (мёртвый код, см. AUDIT §9) |
| остальное | без изменений: движок, store, rowfmt, providers, config |

## Данные

| путь | что там |
|---|---|
| `backend/tasks.db` | база задач и лог событий |
| `output*.txt`, `credentials.txt`, `pending.txt`, `*.lock` | корень репо, контракт регитсрара |
| `backend/logs/` | журнал API |
| `backend/proxy_state.json`, `reghub proxy_health.db` | legacy-архив после миграции в таблицу `proxies` |

Пути задаются одним объектом `backend/app/paths.py:DataPaths`; `reghub/config.py`
читает те же значения через `backend.app.paths`, поэтому относительные имена
файлов (контракт §10.2) сохраняются, меняется только базовый каталог.
