"""Unit tests for the tolerant code normaliser, brand whitelist and context block (no network).

Run from the repo root:  python -m pytest tests/
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402


def canon(text, brand=None):
    return [t.canonical for t in main.find_code_tokens(text, brand)]


# --- Toshiba hex codes: every spelling must yield the same canonical code -------

@pytest.mark.parametrize("text", [
    "toshiba error 000F ?",
    "toshiba error 000f",
    "00 0F this error",
    "Fehler 00-0F am Display",
    "fehler 00 0f",
    "Fehlercode 0f",
    "error 0F",
    "Störung 0 F",
    "es blinkt 0 f",
])
def test_toshiba_spellings_same_code(text):
    assert canon(text) == ["000F"], text


def test_toshiba_hint_lists_spellings():
    hint = main.code_spelling_hint("toshiba error 000F ?")
    assert "000F / 00 0F" in hint and "0F" in hint
    assert hint.startswith("[HINWEIS: Schreibweisen des Codes:")


def test_toshiba_brand_without_error_word():
    assert canon("00 0F", "toshiba") == ["000F"]
    assert canon("was heisst 0F", "toshiba") == ["000F"]


def test_toshiba_numeric_pair_with_context():
    assert canon("Fehler 00 12") == ["0012"]
    assert canon("check code 12 blinkt") == ["0012"]


def test_toshiba_d_code():
    assert canon("Fehler d01") == ["d01"]
    assert canon("error D 01") == ["d01"]


# --- Samsung codes stay Samsung ---------------------------------------------------

@pytest.mark.parametrize("text", ["E101", "e 101", "E-101", "e101 fehler", "Fehler E 101"])
def test_samsung_e_prefix(text):
    assert canon(text) == ["E101"], text


def test_samsung_bare_code_whole_message():
    assert canon("101?") == ["101"]
    assert canon("465") == ["465"]


def test_samsung_bare_code_with_context():
    assert canon("Fehler 101 an der Anlage") == ["101"]


def test_samsung_hint_spellings():
    hint = main.code_spelling_hint("E101")
    assert "E101 / E 101 / E-101 / 101" in hint


def test_samsung_not_read_as_toshiba():
    # E101 is also valid hex; the Samsung reading wins and no second token appears.
    assert [t.family for t in main.find_code_tokens("E101")] == ["samsung"]
    assert [t.family for t in main.find_code_tokens("error 101")] == ["samsung"]


def test_samsung_codes_untouched_for_toshiba_style_text():
    assert canon("Fehler 000F") == ["000F"]
    assert "101" not in canon("Fehler 000F")


# --- Negative cases ---------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Wie viel kostet eine Anlage mit 3,5 kW?",
    "Im Jahr 2026 wurde sie installiert",
    "Was bedeutet R32?",
    "Kältemittel R410A nachfüllen",
    "Modell RAS-10B2AVG-E2 Installation",
    "Gerät AR60F09 reinigen",
    "Ist das Gerät MUZ-LN25VG gut?",
    "Wie wartet man die Anlage am besten?",
    "Das ist ein 5 A Automat",
    "Bitte Preis von 12 Monaten Wartung",
])
def test_non_codes_ignored(text):
    assert canon(text) == [], text
    assert main.code_spelling_hint(text) is None


@pytest.mark.parametrize("text", ["Modell RAS-10B2AVG-E2", "AR60F09", "2026", "R32", "3,5 kW"])
def test_non_codes_ignored_even_with_toshiba_brand(text):
    assert canon(text, "toshiba") == [], text


def test_no_english_words_as_hex():
    # "face", "dead", "ab" are hex-only letters but contain no digit
    assert canon("Fehler face dead ab", "toshiba") == []


# --- Brand whitelist / context block ----------------------------------------------

@pytest.mark.parametrize("value,expected", [
    ("samsung", "samsung"), ("Toshiba", "toshiba"), (" mitsubishi ", "mitsubishi"),
    ("andere", "andere"), ("LG", None), ("", None), (None, None), (5, None), ("samsung; drop", None),
])
def test_brand_whitelist(value, expected):
    assert main.normalize_brand(value) == expected


def test_lookup_allowed_per_brand():
    assert main.lookup_allowed_for_brand(None)
    assert main.lookup_allowed_for_brand("samsung")
    assert main.lookup_allowed_for_brand("andere")
    assert not main.lookup_allowed_for_brand("toshiba")
    assert not main.lookup_allowed_for_brand("mitsubishi")


def test_context_block_brand_and_followup():
    block = main.build_context_block("toshiba")
    assert "Der Nutzer fragt zu Marke Toshiba; antworte nur mit Informationen zu dieser Marke" in block
    assert "genau EINE kurze Rückfrage" in block
    assert "Erfinde keine Werte" in block and "Fachtechniker" in block
    assert "Marke" in main.build_context_block(None)
    assert "Der Nutzer fragt zu Marke" not in main.build_context_block(None)
    assert "unbekannt" in main.build_context_block("andere")


# --- Fallback wording ---------------------------------------------------------------

def test_english_fallback_becomes_german():
    out = main.ensure_referral("There is no verified information about this. Please contact Eden Klima.")
    assert "please contact" not in out.lower()
    assert "keine gesicherten Informationen" in out
    assert "eden-klima.at" in out


def test_no_info_answer_gets_followup_prompt():
    out = main.ensure_referral("Dazu habe ich keine gesicherten Informationen.")
    assert "Marke, Modell" in out and "eden-klima.at" in out


def test_no_info_with_own_question_not_doubled():
    out = main.ensure_referral("Keine gesicherten Informationen. Welche Marke ist es?")
    assert "Marke, Modell" not in out


def test_inline_expansion_adds_spaced_toshiba_code():
    out = main.expand_codes_inline("toshiba error 000F ?", "toshiba")
    assert "000F (Fehlercode 00 0F)" in out


def test_inline_expansion_leaves_samsung_and_plain_text_alone():
    assert main.expand_codes_inline("Fehler E101", None) == "Fehler E101"
    assert main.expand_codes_inline("Klima kühlt nicht", "toshiba") == "Klima kühlt nicht"
