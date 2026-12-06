# language: Python, file: reghub/httpflow.py
"""Compatibility shim around the TokenHarbor provider.

The chain lives in `providers/tokenharbor.py`.  `wait_for_verify_link` and
`recover_keys` remain importable here because `legacy_selenium.py` imports the
former and must not be modified.
"""

from typing import Optional, Tuple

from .providers.tokenharbor import (  # noqa: F401
    TokenHarborProvider, extract_verify_link, recover_keys, register_one,
    wait_for_verify_link,
)

__all__ = [
    "TokenHarborProvider", "extract_verify_link", "recover_keys",
    "register_one", "wait_for_verify_link",
]