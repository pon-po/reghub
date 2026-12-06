"""Browse and export locally stored accounts, scoped by provider."""

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, PlainTextResponse

from reghub.providers.registry import get_provider

from ..core.logging import log_event
from ..models import AccountList, ValidateRequest
from ..services import accounts as service

router = APIRouter(prefix="/accounts", tags=["accounts"])


def _require_provider(slug: str) -> None:
    try:
        get_provider(slug)
    except KeyError:
        raise HTTPException(404, f"unknown provider: {slug}") from None


@router.get("")
def list_accounts(limit: int = Query(500, ge=1, le=5000),
                  offset: int = Query(0, ge=0), q: str = "",
                  provider: str = "tokenharbor") -> AccountList:
    if provider == "all":
        items = service.all_accounts_any()
    else:
        _require_provider(provider)
        items = service.all_accounts(provider)
    if q:
        needle = q.lower()
        items = [item for item in items if needle in item["email"].lower()
                 or needle in item["api_key"].lower()]
    return AccountList(items=items[offset:offset + limit], **service.counts(items))


@router.post("/validate")
def validate_accounts(payload: ValidateRequest) -> dict:
    _require_provider(payload.provider)
    keys = ([item["api_key"] for item in service.all_accounts(payload.provider)]
            if payload.all else payload.keys)
    if not keys:
        raise HTTPException(400, "no keys to validate")
    results = service.validate_keys(keys, payload.provider)
    log_event("accounts.validated", count=len(results), provider=payload.provider)
    return {"items": results}


@router.get("/export.csv")
def export_csv(provider: str = "tokenharbor") -> PlainTextResponse:
    _require_provider(provider)
    return PlainTextResponse(
        service.export_csv(provider), media_type="text/csv",
        headers={"Content-Disposition":
                 f"attachment; filename=accounts-{provider}.csv"})


@router.get("/export.json")
def export_json(provider: str = "tokenharbor") -> JSONResponse:
    _require_provider(provider)
    return JSONResponse(content=service.all_accounts(provider))
