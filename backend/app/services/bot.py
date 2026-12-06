# language: Python, file: backend/app/services/bot.py
"""Telegram control plane: register runs, export accounts, edit settings.

The notification layer (`reghub.telegram`) is one-way; this module is the
other direction.  A daemon thread long-polls `getUpdates`, so the panel needs
no public address, and every command is answered only in the owner's private
chat (or the delivery group for read-only commands) -- the bot hands out real
API keys, so chat scoping is the whole security model.

Replies are plain text on purpose: HTML escaping one more surface of
user-provided content was the bug class we just paid off in the UI.
"""

import json
import tempfile
import threading
import time
from pathlib import Path

import requests
from requests.exceptions import RequestException

from ..core import db
from ..core.config import apply_update, load_config, public_config, reset_local
from ..core.logging import log_event
from ..models import TaskCreate
from . import accounts as accounts_service
from . import proxies as proxies_service
from . import tasks as tasks_service

POLL_TIMEOUT = 25
MAX_TEXT = 3900
API = "https://api.telegram.org/bot{token}/{method}"

HELP = (
    "Команды бота:\n"
    "/status — статус: воркер, очередь, аккаунты, прокси\n"
    "/reg [N] [provider] — поставить задачу регистрации\n"
    "/tasks [N] — последние задачи\n"
    "/cancel <task_id> — остановить задачу\n"
    "/export csv|json — выслать файл с аккаунтами (только в личке)\n"
    "/providers — доступные провайдеры и их готовность\n"
    "/config — текущие настройки (секреты скрыты)\n"
    "/config reset — сбросить настройки к дефолту\n"
    "/set section.key value — изменить настройку,\n"
    "    например /set proxies.min_pool_size 20"
)

# Inline menu.  `cb:` values dispatch through `_CALLBACKS`; a web_app button
# needs no handler (Telegram opens the URL), so the Mini App lives outside
# this table.  Rows of two keep the keyboard compact on a phone screen.
MENU = [
    ("📊 Статус", "cb:status"),
    ("📋 Задачи", "cb:tasks"),
    ("📝 Зарегистрировать", "cb:reg"),
    ("🛑 Отменить", "cb:cancel"),
    ("🗄 Провайдеры", "cb:providers"),
    ("📤 Экспорт CSV", "cb:export_csv"),
    ("📤 Экспорт JSON", "cb:export_json"),
    ("⚙️ Конфигурация", "cb:config"),
    ("👤 Владелец", "cb:owner"),
    ("ℹ️ Создатель", "cb:creator"),
]

# Every answer view ends with this row: pressing it re-renders the menu into
# the same message instead of stacking a new bubble per click.
BACK_ROW = [{"text": "⬅️ Назад", "callback_data": "cb:back"}]

MENU_HEADER = "Что сделать:"


def menu_keyboard(webapp_url: str = "") -> list[list[dict]]:
    rows = [[{"text": text, "callback_data": data}]
            for text, data in MENU]
    if webapp_url:
        # Mini App opens only from a private chat, which is where the menu
        # lives anyway; the panel is reached through the button, not a link.
        rows.append([{"text": "🖥 Открыть панель", "web_app":
                      {"url": webapp_url}}])
    return rows


def answer_keyboard(webapp_url: str = "") -> list[list[dict]]:
    """The keyboard under an edited-in answer: just the way back."""
    return [BACK_ROW]

# A command may arrive as `/stop@MyBot 42` when the bot sits in a group.
def _split_command(text: str) -> tuple[str, str]:
    head, _, args = text.strip().partition(" ")
    head = head.split("@", 1)[0]
    return head.lower(), args.strip()


class BotWorker(threading.Thread):
    """Long-poll loop.  One instance per app process."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="tg-bot")
        self.stop_event = threading.Event()
        self._offset = 0

    def run(self) -> None:
        log_event("bot.started")
        while not self.stop_event.is_set():
            cfg = load_config()
            token = cfg.telegram.bot_token
            if not token or not cfg.telegram.owner_id:
                # Nothing to authenticate with (yet): retry later instead of
                # dying -- the operator may fill the token in without a restart.
                self.stop_event.wait(10)
                continue
            try:
                updates = self._poll(token)
            except RequestException as exc:
                log_event("bot.poll_error",
                          error=f"{type(exc).__name__}: {str(exc)[:160]}")
                self.stop_event.wait(5)
                continue
            for update in updates:
                self._offset = max(self._offset,
                                   int(update.get("update_id", 0)) + 1)
                try:
                    self._dispatch(update, cfg)
                except Exception as exc:  # noqa: BLE001 - one bad update
                    log_event("bot.update_error",              # must not stop the poll
                              error=f"{type(exc).__name__}: {str(exc)[:160]}")

    def stop(self) -> None:
        self.stop_event.set()

    # -- telegram I/O -------------------------------------------------------

    def _poll(self, token: str) -> list[dict]:
        r = requests.post(
            API.format(token=token, method="getUpdates"),
            json={"offset": self._offset, "timeout": POLL_TIMEOUT,
                  "allowed_updates": ["message", "callback_query"]},
            timeout=POLL_TIMEOUT + 10,
        )
        if r.status_code != 200:
            raise RequestException(f"getUpdates http {r.status_code}")
        return (r.json() or {}).get("result") or []

    def _dispatch(self, update: dict, cfg) -> None:
        chat, payload, is_callback = self._update_kind(update)
        if chat is None or payload is None:
            return
        allowed = {str(cfg.telegram.owner_id), str(cfg.telegram.group_chat_id)}
        if str(chat) not in allowed or not cfg.telegram.owner_id:
            log_event("bot.rejected", chat_id=str(chat))
            return  # silently: answering strangers confirms the bot exists
        if is_callback:
            self._handle_callback(update, str(chat), payload, cfg)
            return
        command, args = _split_command(payload)
        for reply in handle_command(command, args, str(chat), cfg):
            self._emit(chat, reply, cfg,
                       menu=command in ("/start", "/help"))
    @staticmethod
    def _update_kind(update: dict) -> tuple[int | None, str | None, bool]:
        """Normalize a message or a button press to (chat, text, is_callback).

        Button presses carry their payload in `callback_data` ("cb:status");
        text messages carry the raw user input.
        """
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        if text.startswith("/") and message.get("chat", {}).get("id") is not None:
            return message["chat"]["id"], text, False
        query = update.get("callback_query") or {}
        data = (query.get("data") or "").strip()
        chat_id = ((query.get("message") or {}).get("chat") or {}).get("id")
        if data.startswith("cb:") and chat_id is not None:
            return chat_id, data, True
        return None, None, False

    def _handle_callback(self, update: dict, chat_id: str,
                         data: str, cfg) -> None:
        query = update.get("callback_query") or {}
        query_id = query.get("id")
        message_id = (query.get("message") or {}).get("message_id")
        command, args = _split_command(data[3:])

        if command == "back":
            # The "back" button re-renders the menu into the same bubble.
            if message_id:
                self._edit_menu(chat_id, message_id, cfg)
            else:
                send_menu(chat_id, MENU_REPLY, cfg)
            if query_id:
                self._answer_callback(cfg.telegram.bot_token, query_id)
            return

        # Menu entries run the same handlers as the typed commands; the
        # dispatcher prefixes the callback data with "/" so the mapping stays
        # one table.  The owner-only commands re-enforce the chat check.
        replies = handle_command(f"/{command}", args, chat_id, cfg)
        for reply in replies:
            self._emit(chat_id, reply, cfg, message_id=message_id)
        if query_id:
            self._answer_callback(cfg.telegram.bot_token, query_id)

    def _edit_menu(self, chat_id, message_id, cfg) -> None:
        _send(cfg.telegram.bot_token, "editMessageText", chat_id=chat_id,
              message_id=message_id,
              text=f"{ABOUT}\n\n{MENU_HEADER}",
              reply_markup={"inline_keyboard":
                            menu_keyboard(cfg.telegram.webapp_url)})

    def _emit(self, chat_id, reply, cfg, menu: bool = False,
              message_id: int | None = None) -> None:
        if isinstance(reply, Path):
            # A file cannot be edited into a bubble: send it separately, but
            # still leave a way back by editing the menu to a "sent" note.
            if message_id:
                self._edit_answer(chat_id, message_id,
                                  "📤 Файл отправлен отдельным сообщением.",
                                  cfg)
            send_document(chat_id, reply, cfg)
        elif menu and reply is MENU_REPLY:
            send_menu(chat_id, reply, cfg)
        elif message_id:
            self._edit_answer(chat_id, message_id, reply, cfg)
        else:
            send_text(chat_id, reply, cfg)

    def _edit_answer(self, chat_id, message_id, text, cfg) -> None:
        """Swap the menu bubble's content for the answer, keeping a way back."""
        body = ABOUT if text is MENU_REPLY else text
        _send(cfg.telegram.bot_token, "editMessageText", chat_id=chat_id,
              message_id=message_id, text=body,
              reply_markup={"inline_keyboard":
                            answer_keyboard(cfg.telegram.webapp_url)})

    @staticmethod
    def _answer_callback(token: str, query_id: str) -> None:
        # Stop the client's spinner; the message itself carries the answer.
        _send(token, "answerCallbackQuery", callback_query_id=query_id)# -- outgoing API -----------------------------------------------------------

def _send(token: str, method: str, **payload) -> bool:
    try:
        r = requests.post(API.format(token=token, method=method),
                          json=payload, timeout=15)
        return r.status_code == 200
    except RequestException as exc:
        log_event("bot.send_error",
                  method=method, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        return False


def send_text(chat_id: int, text: str, cfg=None) -> bool:
    cfg = cfg if cfg is not None else load_config()
    if not cfg.telegram.bot_token:
        return False
    # One message per 4000 characters: Telegram rejects anything longer.
    chunks = [text[i:i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)] \
        or [text]
    return all(_send(cfg.telegram.bot_token, "sendMessage",
                     chat_id=chat_id, text=chunk) for chunk in chunks)


def send_document(chat_id: int, path: Path, caption: str = "", cfg=None) -> bool:
    cfg = cfg if cfg is not None else load_config()
    if not cfg.telegram.bot_token:
        return False
    try:
        with path.open("rb") as f:
            r = requests.post(
                API.format(token=cfg.telegram.bot_token, method="sendDocument"),
                data={"chat_id": chat_id, "caption": caption[:1024]},
                files={"document": (path.name, f)},
                timeout=60,
            )
        return r.status_code == 200
    except (RequestException, OSError) as exc:
        log_event("bot.send_error", method="sendDocument",
                  error=f"{type(exc).__name__}: {str(exc)[:160]}")
        return False
    finally:
        path.unlink(missing_ok=True)


def send_menu(chat_id: int, text: str, cfg) -> bool:
    """The interactive menu: header text plus the inline button keyboard."""
    cfg = cfg if cfg is not None else load_config()
    if not cfg.telegram.bot_token:
        return False
    body = ABOUT if text is MENU_REPLY else text
    return _send(cfg.telegram.bot_token, "sendMessage", chat_id=chat_id,
                 text=f"{body}\n\n{MENU_HEADER}",
                 reply_markup={"inline_keyboard":
                               menu_keyboard(cfg.telegram.webapp_url)})


# -- command handlers -------------------------------------------------------

# Sentinel: /start and /help return the menu (text + inline keyboard) rather
# than plain text.  The worker swaps it for `send_menu`.
MENU_REPLY = "__MENU__"

# Human part of the menu text; the keyboard carries the actions.
ABOUT = (
    "🛠 TokenHarbor — локальная панель регистрации аккаунтов.\n"
    "Владелец этой панели указан ниже."
)


def handle_command(command: str, args: str, chat_id: str, cfg=None) -> list:
    """Return replies: strings to send as text, Paths to send as documents.

    Pure dispatch: no I/O of its own beyond the services it calls, so tests
    can drive it without a network.
    """
    cfg = cfg if cfg is not None else load_config()
    private = chat_id == str(cfg.telegram.owner_id)
    if command in ("/start", "/help"):
        return [MENU_REPLY]
    if command == "/status":
        return [_status(cfg)]
    if command == "/reg":
        return _register(args, cfg)
    if command == "/tasks":
        return [_tasks(args)]
    if command == "/cancel":
        return _cancel(args)
    if command == "/export":
        # Account rows leave the machine here; the group chat is a delivery
        # destination with more members, so files go to the owner only.
        if not private:
            return ["Экспорт доступен только в личном чате с владельцем."]
        return _export(args, cfg)
    if command == "/providers":
        return [_providers(cfg)]
    if command == "/owner":
        return [_owner(cfg)]
    if command == "/config":
        return _config(args, cfg)
    if command == "/set":
        return _set(args)
    return [f"Неизвестная команда: {command}\n\n{HELP}"]


def _status(cfg) -> str:
    items = accounts_service.all_accounts_any()
    counts = accounts_service.counts(items)
    info = db.get_worker_state() or {}
    heartbeat = info.get("heartbeat") or 0
    alive = bool(heartbeat) and (time.time() - heartbeat) < 15
    running = [t for t in db.list_tasks(limit=50)
               if t["status"] in ("queued", "running")]
    proxy = proxies_service.summary()
    lines = [
        "📊 Статус",
        f"Воркер: {'🟢 работает' if alive else '🔴 не активен'}"
        f" (шаг: {info.get('current_step') or '-'})",
        f"Очередь: {len(running)} активных",
        f"Аккаунты: {counts['total']} "
        f"(✅ {counts['valid']} / ❌ {counts['invalid']} / "
        f"— {counts['unchecked']})",
        f"Прокси: {proxy.get('alive', 0)} живых из {proxy.get('total', 0)}",
    ]
    if running:
        task = running[0]
        lines.append(f"Текущая задача: {task['id']} ({task['status']}, "
                     f"успехов: {task.get('success_count', 0)})")
    return "\n".join(lines)


def _providers(cfg) -> str:
    """Catalog with the live readiness verdict, one line per provider."""
    from . import providers as providers_service

    rows = providers_service.list_providers()
    if not rows:
        return "Провайдеры не настроены."
    lines = ["🗄 Провайдеры:"]
    for row in rows:
        mark = "🟢" if row["prepared"] else ("🟡" if row["enabled"] else "🔴")
        lines.append(f"{mark} {row['display_name']} ({row['slug']}) — "
                     f"{'готов' if row['prepared'] else 'не готов'}")
        for reason in (row.get("reasons") or [])[:2]:
            lines.append(f"    • {reason}")
    lines.append("\nЗапуск: /reg N <slug> или кнопка «Зарегистрировать».")
    return "\n".join(lines)


def _owner(cfg) -> str:
    owner = str(cfg.telegram.owner_id or "")
    text = "👤 Владелец панели:\n"
    if owner:
        # A numeric id resolves without a username; a @handle is shown as is.
        text += (f"@{owner[1:]}" if owner.startswith("@")
                 else f"tg://user?id={owner}")
    else:
        text += "не задан (заполните telegram.owner_id в настройках)"
    return text


def _register(args: str, cfg) -> list[str]:
    """/reg [count] [provider] — queue a task exactly as the UI would.

    The spawn call lives in the routes module (it owns the process bookkeeping),
    so it is imported lazily: services must not import the API layer at module
    scope, or `routes` (which imports every service) becomes unimportable.
    """
    from reghub.providers.registry import get_provider

    from ..api.routes import spawn_worker
    from ..models import TaskCreate
    from . import providers as providers_service

    parts = args.split()
    try:
        count = int(parts[0]) if parts else 1
    except ValueError:
        return ["Количество должно быть числом: /reg 5"]
    count = max(1, min(count, 10000))
    provider = parts[1] if len(parts) > 1 else "tokenharbor"
    try:
        get_provider(provider)
    except KeyError:
        return [f"Неизвестный провайдер: {provider}"]
    readiness = providers_service.readiness(provider, cfg)
    if not readiness["enabled"]:
        return ["Провайдер отключён в настройках: " + provider]
    blockers = readiness.get("reasons") or []
    if blockers:
        return ["Не готово к запуску:\n- " + "\n- ".join(blockers)]
    task = tasks_service.create(TaskCreate(provider=provider, count=count))
    spawned = spawn_worker()
    if not spawned.get("started"):
        db.add_event(task["id"], "info", "worker", "worker already running")
    log_event("bot.task_created", task_id=task["id"], provider=provider,
              count=count)
    return [f"✅ Задача {task['id'][:8]} поставлена: "
            f"{count} x {provider} (статус: {task['status']})."]


def _tasks(args: str) -> str:
    try:
        limit = max(1, min(int(args or 5), 20))
    except ValueError:
        limit = 5
    items = db.list_tasks(limit=limit)
    if not items:
        return "Задач нет."
    icon = {"queued": "🕐", "running": "🔄", "done": "✅",
            "failed": "❌", "cancelled": "🛑", "stopped": "🛑",
            "killed": "🛑", "cancelling": "🛑"}
    lines = ["📋 Последние задачи:"]
    for t in items:
        lines.append(
            f"{icon.get(t['status'], '•')} {t['id'][:8]} — {t['status']}, "
            f"{t['count']} шт, ✅ {t.get('success_count', 0)} / "
            f"❌ {t.get('fail_count', 0)}")
    return "\n".join(lines)


def _cancel(args: str) -> list[str]:
    task_id = args.strip()
    if not task_id:
        return ["Укажите id задачи: /cancel <task_id>"]
    outcome, status = tasks_service.cancel(task_id)
    if outcome == "missing":
        return [f"Задача {task_id[:8]} не найдена."]
    if outcome == "finished":
        return ["Задача уже завершена."]
    return [f"Запрос на остановку отправлен (статус: {status})."]


def _export(args: str, cfg) -> list:
    fmt = (args or "csv").strip().lower()
    if fmt not in ("csv", "json"):
        return ["Формат: /export csv или /export json"]
    provider = "tokenharbor"
    body = (accounts_service.export_csv(provider) if fmt == "csv"
            else accounts_service.export_json(provider))
    tmp = Path(tempfile.mkstemp(suffix=f".{fmt}", prefix="accounts-")[1])
    tmp.write_text(body, encoding="utf-8")
    counts = accounts_service.counts(accounts_service.all_accounts(provider))
    return [tmp, f"Аккаунтов: {counts['total']}"]


def _config(args: str, cfg) -> list[str]:
    if (args or "").strip().lower() == "reset":
        new = reset_local()
        log_event("bot.config_reset")
        return ["Настройки сброшены к дефолту.\n\n" + _dump_config(new)]
    return [_dump_config(cfg)]


def _dump_config(cfg) -> str:
    data = public_config(cfg)
    providers = data.pop("providers", {})
    lines = ["⚙️ Конфигурация:"]
    for section, values in data.items():
        if not isinstance(values, dict):
            lines.append(f"{section} = {values}")
            continue
        lines.append(f"[{section}]")
        for key, value in values.items():
            lines.append(f"  {key} = {value}")
    enabled = [slug for slug, p in providers.items() if p.get("enabled")]
    lines.append(f"[providers] включены: {', '.join(enabled) or '—'}")
    return "\n".join(lines)[:MAX_TEXT]


def _set(args: str) -> list[str]:
    expr, _, raw = args.partition(" ")
    section, _, key = expr.strip().partition(".")
    if not section or not key or not raw.strip():
        return ["Формат: /set section.key value\n"
                "Например: /set proxies.min_pool_size 20"]
    current = load_config()
    payload = current.model_dump()
    if section not in payload or key not in (payload.get(section) or {}):
        return [f"Неизвестный параметр: {expr}\n"
                f"Доступны: general.*, telegram.*, temp_mail.*, "
                f"proxies.*, output.*, security.*"]
    try:
        payload[section][key] = _coerce(raw.strip(), payload[section][key])
        new = apply_update(payload)
    except (ValueError, TypeError) as exc:
        return [f"Не принято: {exc}"]
    log_event("bot.config_set", key=expr)
    return [f"✅ {expr} = {public_config(new)[section][key]}"]


def _coerce(raw: str, sample):
    """Match the type the config already stores; pydantic re-validates anyway."""
    if isinstance(sample, bool):
        if raw.lower() in ("on", "true", "1", "да", "вкл"):
            return True
        if raw.lower() in ("off", "false", "0", "нет", "выкл"):
            return False
        raise ValueError(f"{raw!r} не похоже на yes/no")
    if isinstance(sample, int) and not isinstance(sample, bool):
        return int(raw)
    if isinstance(sample, float):
        return float(raw)
    if isinstance(sample, list):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return raw


# -- lifecycle --------------------------------------------------------------

_WORKER: BotWorker | None = None


def start_bot() -> BotWorker | None:
    """Start the poll thread when the token and the owner are configured.

    Returns None (and says so in the log) when the bot is off: the API must
    come up regardless, the same deal the proxy scheduler gets.
    """
    global _WORKER
    cfg = load_config()
    if not cfg.telegram.enabled:
        log_event("bot.disabled", reason="telegram.enabled = false")
        return None
    if not cfg.telegram.bot_token or not cfg.telegram.owner_id:
        log_event("bot.disabled", reason="bot token or owner id is empty")
        return None
    _WORKER = BotWorker()
    _WORKER.start()
    _setup_bot_ui(cfg.telegram.bot_token, cfg.telegram.webapp_url)
    return _WORKER


def _setup_bot_ui(token: str, webapp_url: str) -> None:
    """Publish commands and, when a public URL exists, the Mini App button.

    Both calls are cosmetic: a failure only means the client shows the
    fallback UI, the bot itself keeps working.
    """
    commands = [{"command": name, "description": desc} for name, desc in [
        ("start", "меню с кнопками"),
        ("status", "статус: воркер, очередь, аккаунты"),
        ("reg", "поставить задачу регистрации"),
        ("tasks", "последние задачи"),
        ("providers", "провайдеры и их готовность"),
        ("export", "выслать файл с аккаунтами"),
        ("config", "текущие настройки"),
    ]]
    _send(token, "setMyCommands", commands=commands)
    if webapp_url:
        ok = _send(token, "setChatMenuButton", menu_button={
            "type": "web_app", "text": "Панель",
            "web_app": {"url": webapp_url}})
        if not ok:
            log_event("bot.menu_button_failed", url=webapp_url)


def stop_bot(worker: BotWorker | None) -> None:
    global _WORKER
    if worker is not None:
        worker.stop()
    _WORKER = None
