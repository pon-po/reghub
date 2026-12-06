# language: Python, file: reghub/providers/__init__.py
"""Provider plugins.  `registry.discover()` imports every module in this
package, so adding a provider means adding one file."""

from .base import Account, BaseProvider, Outcome, RegistrationContext
from .registry import all_providers, discover, get_provider

__all__ = [
    "Account", "BaseProvider", "Outcome", "RegistrationContext",
    "all_providers", "discover", "get_provider",
]