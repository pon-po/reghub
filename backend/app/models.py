# language: Python, file: backend/app/models.py
"""Pydantic request/response schemas.

Account records are read from `output.txt`; nothing here persists accounts.
"""

from typing import Any, Optional

from pydantic import BaseModel, Field


# ============================== TASKS ==============================

class TaskCreate(BaseModel):
    provider: str = "tokenharbor"
    count: int = Field(default=1, ge=1, le=10000)
    workers: int = Field(default=0, ge=0, le=64)
    source: str = "proxyscrape"
    email: str = ""
    password: str = ""
    proxy: str = ""


class TaskOut(BaseModel):
    id: str
    provider: str
    count: int
    status: str
    created_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    success_count: int = 0
    fail_count: int = 0
    error: Optional[str] = ""
    stop_requested: int = 0
    cancel_requested_at: Optional[float] = None
    worker_pid: Optional[int] = None
    options: dict = Field(default_factory=dict)


class TaskList(BaseModel):
    items: list[TaskOut]
    total: int


# ============================== ACCOUNTS ==============================

class AccountOut(BaseModel):
    n: int
    api_key: str
    email: str
    password: str
    line: str
    created_at: Optional[str] = None
    provider: str = "tokenharbor"
    key_valid: Optional[str] = None
    tg_sent: bool = False


class AccountList(BaseModel):
    items: list[AccountOut]
    total: int
    valid: int = 0
    invalid: int = 0
    unchecked: int = 0


class ValidateRequest(BaseModel):
    keys: list[str] = Field(default_factory=list)
    all: bool = False
    # Which provider's key answers the probe: `cheapllm` and `tokenharbor`
    # speak different hosts, and a key is only meaningful against its own.
    provider: str = "tokenharbor"


# ============================== PROVIDERS ==============================

class ProviderOut(BaseModel):
    """One catalog row.  Read-only on purpose: there is no write counterpart."""

    slug: str
    display_name: str
    base_url: str = ""
    model: str = ""
    needs_proxy: bool = False
    needs_email: bool = False
    enabled: bool = True
    prepared: bool = False
    # A stable code, not prose: the UI owns the wording, the registry owns the
    # fact.  Empty means the provider has nothing to warn about.
    warning: str = ""
    reasons: list[str] = Field(default_factory=list)


class PreparedOut(BaseModel):
    slug: str
    enabled: bool = True
    prepared: bool
    reasons: list[str] = Field(default_factory=list)


# ============================== PROXIES ==============================

class ProxyOut(BaseModel):
    id: Optional[int] = None
    host_port: str
    scheme: str = "socks5"
    protocol: str = ""
    source: str = ""
    status: str = "unknown"
    latency: Optional[float] = None
    country: str = ""
    ip: str = ""
    uses: int = 0
    fail_count: int = 0
    last_checked: Optional[float] = None
    last_used: Optional[float] = None
    added_at: Optional[float] = None
    error: Optional[str] = ""


class ProxyList(BaseModel):
    items: list[ProxyOut]
    total: int
    alive: int
    dead: int


class ProxyStats(BaseModel):
    total: int = 0
    alive: int = 0
    dead: int = 0
    unknown: int = 0
    blocked: int = 0
    avg_latency_ms: Optional[float] = None
    by_source: list[dict] = Field(default_factory=list)
    series: list[dict] = Field(default_factory=list)


class ProxySourceInfo(BaseModel):
    name: str
    kind: str = "free"
    description: str = ""
    enabled: bool = False
    available: bool = True


class ProxyValidateRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    all: bool = False


class ProxyAdd(BaseModel):
    lines: str = ""


class ProxyCheckRequest(BaseModel):
    host_ports: list[str] = Field(default_factory=list)
    all: bool = False
    timeout_sec: int = Field(default=10, ge=1, le=60)
    # Wall-clock ceiling for the whole batch. Whatever has not answered by then
    # comes back as `timeout` and keeps its stored health -- a fast pass must
    # never fabricate a death.
    budget_sec: Optional[float] = Field(default=None, ge=1, le=120)


# ============================== MAIL ==============================

class MailTestRequest(BaseModel):
    proxy: str = ""


class MailTestResult(BaseModel):
    ok: bool
    address: str = ""
    messages: int = 0
    elapsed: float = 0.0
    error: Optional[str] = ""


# ============================== SETTINGS ==============================

class SettingsUpdate(BaseModel):
    config: dict


# ============================== TELEGRAM ==============================

class TelegramTestRequest(BaseModel):
    text: str = ""


class TelegramTestResult(BaseModel):
    ok: bool
    error: Optional[str] = ""
    sent_count: int = 0


# ============================== DASHBOARD ==============================

class Widget(BaseModel):
    id: str
    title: str
    kind: str
    data: Any = None


# ============================== SYSTEM ==============================

class SystemOut(BaseModel):
    python: str
    platform: str
    cpu_percent: float
    memory_percent: float
    disk_percent: float
    uptime_sec: float
    version: str = "2.0.0"
