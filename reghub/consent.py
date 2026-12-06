# language: Python, file: reghub/consent.py
"""Free-model consent text, reconstructed byte-for-byte from the dashboard modal.

`POST /api/me/privacy` with `free_models_enabled: true` only succeeds when
`shown_text` matches the string the server builds for the account's current
`required_consent_version` (a mismatch answers `stale_text`).  The modal posts
its own `innerText`, which is the per-account model labels glued onto a fixed
paragraph.  Reproducing that here lets an HTTP-only registrar turn free models
on right after signup -- no browser in the chain.
"""

from typing import List

_TAIL = (
    "Turn on free models to start using them. You can turn this off anytime. "
    "Turning this off stops future free-route collection and new "
    "interest-category processing, and disables free models; your existing "
    "interest summary stops being used within 20 days, and data already "
    "collected while it was on may be retained."
)

_BODY = (
    "Token Harbor may keep the requests and responses you send through free "
    "models and use them for service diagnostics, safety, optimization, and to "
    "evaluate and improve models and products. Your consent also covers free "
    "models we add later. Our staff may read free-route conversations and may "
    "use third-party AI tools to help analyze them, and the providers that "
    "serve free models may use them under their own terms, including to train "
    "their own models. We do not train models on them ourselves. We also use "
    "the free-route content you share to infer broad interest categories, only "
    "to choose which Token Harbor offers and promotions we show you on our own "
    "website and apps; we do not give them to advertisers or other third "
    "parties. Token Harbor does not use paid-route prompts or responses to "
    "train models, and does not store them, apart from a cache of up to five "
    "minutes and short excerpts kept when an automated safety check flags a "
    "request. The providers that serve your request process them under their "
    "own terms."
)


def join_labels(labels: List[str]) -> str:
    """`["A", "B", "C"]` -> `"A, B and C"` -- the modal's own joining."""
    labels = [str(x).strip() for x in labels if str(x).strip()]
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    return ", ".join(labels[:-1]) + " and " + labels[-1]


def build_shown_text(labels: List[str]) -> str:
    """The exact `shown_text` the free-model consent modal would post."""
    joined = join_labels(labels)
    verb = "is" if len([x for x in labels if str(x).strip()]) == 1 else "are"
    head = f"{joined} {verb} currently available through explicit free routes."
    return f"{head} {_BODY}\n\n{_TAIL}"
