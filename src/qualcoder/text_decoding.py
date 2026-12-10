from __future__ import annotations

import locale
from pathlib import Path

from charset_normalizer import from_bytes

# Code pages for Latin scripts. charset-normalizer cannot tell them apart on the same bytes and
# may choose cp1250 for Spanish, which changes accented letters. Within this family the detected
# language decides for long text and the system code page for short text.
LATIN_CODE_PAGES = ("cp1250", "cp1252", "cp1254", "cp1257", "cp1258", "latin_1", "iso8859_2",
                    "iso8859_3", "iso8859_4", "iso8859_9", "iso8859_10", "iso8859_13", "iso8859_14",
                    "iso8859_15", "iso8859_16")
# On short text a DOS code page is a guess, on long text it is kept.
DOS_LATIN_CODE_PAGES = ("cp437", "cp775", "cp850", "cp852", "cp857", "cp858")
LANGUAGE_CODE_PAGES = {
    "Danish": "cp1252", "Dutch": "cp1252", "English": "cp1252", "Finnish": "cp1252", "French": "cp1252",
    "German": "cp1252", "Indonesian": "cp1252", "Italian": "cp1252", "Norwegian": "cp1252",
    "Portuguese": "cp1252", "Spanish": "cp1252", "Swedish": "cp1252",
    "Croatian": "cp1250", "Czech": "cp1250", "Hungarian": "cp1250", "Polish": "cp1250",
    "Romanian": "cp1250", "Serbian": "cp1250", "Slovak": "cp1250", "Slovene": "cp1250",
    "Turkish": "cp1254", "Estonian": "cp1257", "Lithuanian": "cp1257", "Vietnamese": "cp1258"}
MIN_BYTES_TO_TRUST_LANGUAGE = 200


def _is_latin_script(text: str) -> bool:
    """True when every letter is in the Latin blocks of Unicode."""

    return all(ord(ch) < 0x250 or 0x1E00 <= ord(ch) <= 0x1EFF or not ch.isalpha() for ch in set(text))


def _latin_code_page(raw_bytes: bytes, best_match, trust_language: bool) -> str | None:
    """Code page for text detected as a Latin script code page, None to keep the detection."""

    long_text = len(raw_bytes) >= MIN_BYTES_TO_TRUST_LANGUAGE
    if not trust_language:
        if best_match.encoding.startswith("utf_") or not _is_latin_script(str(best_match)):
            return None
    elif best_match.encoding not in LATIN_CODE_PAGES and (
            long_text or best_match.encoding not in DOS_LATIN_CODE_PAGES):
        return None
    language = best_match.language.split("\u2014")[0]
    if trust_language and long_text and language in LANGUAGE_CODE_PAGES:
        return LANGUAGE_CODE_PAGES[language]
    system_code_page = locale.getpreferredencoding(False).lower()
    return system_code_page if system_code_page.startswith("cp125") else "cp1252"


def decode_text_with_best_encoding(import_file: str | Path, trust_language: bool = True) -> tuple[str, str]:
    """Decode text bytes using UTF-8 first, then charset-normalizer and fallbacks.
    trust_language: False for tagged records such as RIS, where the language guess is unreliable."""

    path = Path(import_file)
    with open(path, "rb") as sourcefile:
        raw_bytes = sourcefile.read()
    if not raw_bytes:
        return "", "empty"

    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return raw_bytes.decode(encoding), encoding
        except UnicodeDecodeError:
            pass

    best_match = from_bytes(raw_bytes).best()
    if best_match is not None:
        code_page = _latin_code_page(raw_bytes, best_match, trust_language)
        if code_page is not None:
            try:
                return raw_bytes.decode(code_page), code_page
            except UnicodeDecodeError:
                pass
        detected_encoding = best_match.encoding if best_match.encoding else "unknown"
        return str(best_match), detected_encoding

    for encoding in ("cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding), encoding
        except UnicodeDecodeError:
            pass

    return raw_bytes.decode("utf-8", errors="backslashreplace"), "utf-8(backslashreplace)"