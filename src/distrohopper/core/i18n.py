"""Translations.

Source strings are English and live in the code, wrapped in ``_()``.
Translations are plain gettext ``.po`` files in ``distrohopper/locale``, read
directly (no compiled ``.mo`` files), so translators can use any PO editor.

The language comes from the usual environment variables (LANGUAGE,
LC_ALL, LC_MESSAGES, LANG) unless the user picks one in the settings.
"""

from __future__ import annotations

import ast
import os
from importlib import resources

_catalog: dict[str, str | list[str]] = {}
_language = "en"


def _unquote(chunk: str) -> str:
    return ast.literal_eval(chunk)


def parse_po(text: str) -> dict[str, str | list[str]]:
    """Parse the subset of the PO format we use: msgid, msgid_plural, msgstr[n], fuzzy flag."""
    entries: dict[str, str | list[str]] = {}
    msgid: list[str] | None = None
    plural: list[str] | None = None
    msgstr: dict[int, list[str]] = {}
    current: list[str] | None = None
    fuzzy = False

    def flush() -> None:
        nonlocal msgid, plural, msgstr, current, fuzzy
        if msgid is not None and not fuzzy:
            key = "".join(msgid)
            if key:
                if plural is not None:
                    forms = ["".join(msgstr[i]) for i in sorted(msgstr)]
                    if all(forms):
                        entries[key] = forms
                else:
                    value = "".join(msgstr.get(0, []))
                    if value:
                        entries[key] = value
        msgid, plural, msgstr, current, fuzzy = None, None, {}, None, False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("#,") and "fuzzy" in line:
            if msgid is not None:
                flush()
            fuzzy = True
            continue
        if line.startswith("#"):
            continue
        if line.startswith("msgid_plural "):
            plural = [_unquote(line[13:])]
            current = plural
        elif line.startswith("msgid "):
            if msgid is not None:
                was_fuzzy = fuzzy
                flush()
                fuzzy = was_fuzzy
            msgid = [_unquote(line[6:])]
            current = msgid
        elif line.startswith("msgstr["):
            index = int(line[7 : line.index("]")])
            msgstr[index] = [_unquote(line[line.index("]") + 1 :].strip())]
            current = msgstr[index]
        elif line.startswith("msgstr "):
            msgstr[0] = [_unquote(line[7:])]
            current = msgstr[0]
        elif line.startswith('"') and current is not None:
            current.append(_unquote(line))
    flush()
    return entries


def detect_language(env: dict[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(var, "")
        for part in value.split(":"):
            code = part.split(".")[0].split("@")[0].split("_")[0].lower()
            if code and code not in ("c", "posix"):
                return code
    return "en"


def available_languages() -> list[str]:
    langs = ["en"]
    folder = resources.files("distrohopper.locale")
    # Frozen bundles omit directories that have no data files yet.
    if folder.is_dir():
        for entry in folder.iterdir():
            if entry.name.endswith(".po"):
                langs.append(entry.name[:-3])
    return sorted(set(langs))


def setup(language: str | None = None) -> str:
    """Load the catalog for ``language`` (or the environment's). Returns the language in use."""
    global _catalog, _language
    lang = (language or detect_language()).lower()
    _catalog = {}
    _language = "en"
    if lang != "en":
        po = resources.files("distrohopper.locale") / f"{lang}.po"
        if po.is_file():
            _catalog = parse_po(po.read_text(encoding="utf-8"))
            _language = lang
    return _language


def language() -> str:
    return _language


def _(message: str) -> str:
    value = _catalog.get(message)
    return value if isinstance(value, str) else message


def ngettext(singular: str, plural: str, n: int) -> str:
    forms = _catalog.get(singular)
    index = 0 if n == 1 else 1
    if isinstance(forms, list) and len(forms) > index:
        return forms[index]
    return singular if n == 1 else plural


def N_(message: str) -> str:
    """Mark a string for extraction without translating it yet."""
    return message
