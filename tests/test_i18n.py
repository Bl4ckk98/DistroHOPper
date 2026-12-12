"""The Italian catalog covers every string of the program, with the same placeholders."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from distrohopper.core import fmt, i18n

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import i18n as extractor  # noqa: E402

PO = ROOT / "src/distrohopper/locale/it.po"
PLACEHOLDER = re.compile(r"\{[a-z_]*\}")


def test_every_string_is_translated():
    assert extractor.missing("it") == []


def test_placeholders_and_plurals_match():
    catalog = i18n.parse_po(PO.read_text(encoding="utf-8"))
    for msgid, (plural, _places) in extractor.extract().items():
        value = catalog[msgid]
        forms = value if isinstance(value, list) else [value]
        if plural is not None:
            assert len(forms) == 2, msgid
        wanted = sorted(PLACEHOLDER.findall(msgid))
        for form in forms:
            assert sorted(PLACEHOLDER.findall(form)) == wanted, (msgid, form)


def test_no_long_dashes_in_the_interface():
    text = PO.read_text(encoding="utf-8")
    assert "—" not in text and "–" not in text


def test_switching_language_at_runtime():
    try:
        assert "it" in i18n.available_languages()
        assert i18n.setup("it") == "it"
        assert i18n._("Restore") == "Ripristina"
        assert i18n.ngettext("{n} item", "{n} items", 3).format(n=3) == "3 voci"
        assert fmt.size(1_500_000_000) == "1,5 GB"
        assert i18n.setup("en") == "en"
        assert i18n._("Restore") == "Restore"
        assert fmt.size(1_500_000_000) == "1.5 GB"
    finally:
        i18n.setup("en")
