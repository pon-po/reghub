# language: Python, file: reghub/site.py
"""Compatibility shim.

The TokenHarbor client moved to `providers/tokenharbor.py` as
`TokenHarborProvider`.  `SiteClient` is kept as an alias because the old CLI,
the archived Selenium module and external scratch scripts import this name.
"""

from .providers.tokenharbor import (  # noqa: F401
    TokenHarborProvider, action_id, error_code, error_text, extract_verify_link,
    parse_action_fields, recover_keys, register_one, validate_key,
)

SiteClient = TokenHarborProvider

__all__ = [
    "SiteClient", "TokenHarborProvider", "action_id", "error_code",
    "error_text", "extract_verify_link", "parse_action_fields", "recover_keys",
    "register_one", "validate_key",
]