# language: Python, file: reghub/rowfmt.py
"""Account row templates.

The rows files used to be a frozen two-field contract (`n|api_key`).  An
operator who needs a different shape -- one line with the login and the key
next to each other, or just the key -- configures a template instead of the
project being patched:

    "{n}|{api_key}"                     default, tokenharbor rows
    "{provider}|{n}|{api_key}"          default, plugin rows
    "{provider}|{n}|{email}|{password}" default, credentials sidecar
    "{email}|{password}|{api_key}"      everything on one line

A template is literal text with `{field}` placeholders.  The literals are the
separators (`|` by convention) and are matched back on read, so a file written
under one template is parsed under the same template without guessing.

A bare column list is accepted as shorthand -- `acc_id|api_key` means
`{n}|{api_key}` -- because writing the braces is the step people skip.
"""

import re
import string

# Fields a template may use.  Reading a row rebuilds exactly these names, so the
# parser and the writer can never disagree about a column meaning.
FIELDS = ("n", "api_key", "email", "password", "provider", "proxy", "created_at")

# Spellings people write instead of the canonical name.  A row is stored under
# its canonical name, so two aliases of one field are one column.
ALIASES = {
    "acc_id": "n", "id": "n", "index": "n", "number": "n",
    "key": "api_key", "api": "api_key", "token": "api_key",
    "login": "email", "mail": "email",
    "pass": "password", "pwd": "password",
    "slug": "provider", "service": "provider",
    "date": "created_at", "time": "created_at", "ts": "created_at",
}

# `{field}` with no format spec, no conversion, no attribute access.  Anything
# else is a typo waiting to write a wrong column.
_PLACEHOLDER = re.compile(r"\{([a-z_0-9]+)\}")
# A bare column list: `acc_id|api_key`, no braces anywhere.
_BARE_LIST = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*(\|[A-Za-z_][A-Za-z_0-9]*)*$")


def canon(name: str) -> str:
    """The canonical field name for a placeholder."""
    key = (name or "").strip().lower()
    return ALIASES.get(key, key)


def normalize(template: str) -> str:
    """`acc_id|api_key` -> `{n}|{api_key}`.  Anything else is left alone."""
    text = (template or "").strip()
    if not text or "{" in text or "}" in text:
        return text
    if _BARE_LIST.match(text):
        return "|".join("{" + canon(part) + "}" for part in text.split("|"))
    return text


def validate(template: str) -> list[str]:
    """Reasons the template is unusable.  Empty list means it is fine.

    An empty template is valid and means "keep the provider default".
    """
    text = normalize(template)
    if not text:
        return []
    problems: list[str] = []
    for field in _PLACEHOLDER.findall(text):
        if canon(field) not in FIELDS:
            problems.append(
                f"unknown field {{{field}}}; allowed: "
                + ", ".join("{" + name + "}" for name in FIELDS))
    if not _PLACEHOLDER.search(text):
        problems.append("template has no {field} placeholder")
    try:
        parsed = list(string.Formatter().parse(text))
    except ValueError as e:
        problems.append(f"malformed template: {e}")
        parsed = []
    for literal, field, _spec, _conv in parsed:
        if field is not None and _PLACEHOLDER.fullmatch("{" + field + "}") is None:
            problems.append(f"unsupported placeholder {{{field}}}")
    residue = _PLACEHOLDER.sub("", text)
    if "{" in residue or "}" in residue:
        problems.append("unbalanced braces")
    return problems


def fields(template: str) -> list[str]:
    """Canonical placeholder names in the order they first appear."""
    out: list[str] = []
    for name in _PLACEHOLDER.findall(normalize(template)):
        canonical = canon(name)
        if canonical not in out:
            out.append(canonical)
    return out


def render(template: str, values: dict) -> str:
    """Fill a template.  A field with no value renders as an empty string.

    Missing values are not an error: a `profile` row has no email, and a row
    that asks for `{email}` should print an empty column instead of raising
    inside a commit.
    """
    text = normalize(template)
    problems = validate(text)
    if problems:
        raise ValueError("; ".join(problems))

    def _sub(match: re.Match) -> str:
        value = values.get(canon(match.group(1)), "")
        return "" if value is None else str(value)

    return _PLACEHOLDER.sub(_sub, text)


def parse(template: str, line: str) -> dict | None:
    """Read one row back into fields, or None when it does not match.

    The literals are escaped, not guessed: a row written as `n|key` is read by
    the same separators.  A field named twice is captured once, so a template
    can print the login next to the key without the regex failing on a
    duplicate group name.
    """
    text = normalize(template)
    if not text or validate(text):
        return None
    pattern = ""
    names: list[str] = []
    for literal, field, _spec, _conv in string.Formatter().parse(text):
        pattern += re.escape(literal)
        if field is None:
            continue
        canonical = canon(field)
        if canonical in names:
            pattern += ".+?"
        else:
            names.append(canonical)
            pattern += f"(?P<{canonical}>.+?)"
    try:
        match = re.fullmatch(pattern, line)
    except re.error:
        return None
    if match is None:
        return None
    return {name: match.group(name) for name in names}


def row_number(values: dict, index: int) -> int:
    """The account number of a parsed row.

    A template without `{n}` still has to number the accounts somehow: the row
    position is the only honest answer, because nothing else records it.
    """
    raw = str(values.get("n", "")).strip()
    return int(raw) if raw.isdigit() else index + 1