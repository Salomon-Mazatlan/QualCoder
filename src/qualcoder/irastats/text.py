# -*- coding: utf-8 -*-

"""
This file is part of QualCoder.

QualCoder is free software: you can redistribute it and/or modify it under the
terms of the GNU Lesser General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

QualCoder is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
See the GNU General Public License for more details.

You should have received a copy of the GNU Lesser General Public License along with QualCoder.
If not, see <https://www.gnu.org/licenses/>.

Authors: Colin Curtain C, Kai Droege, Justin Missaghieh--Poncet, Lorenzo Salomao
https://github.com/ccbogel/QualCoder
https://qualcoder.wordpress.com/
https://qualcoder.org/
"""

"""Tokenisation, normalisation, stopwords, lemmatization and light stemming.

Lemmatization uses simplemma (MIT licence), included in irastats/vendor with
the dictionaries of French, English, German, Spanish, Italian and Portuguese, so
every installation gives the same lemmas. Light stemming is suffix stripping for French and English.
Stopwords double as function words: they can be removed, or kept as
supplementary forms as IRaMuTeQ does with articles, pronouns and the like.
"""

import logging
import re
import threading
from pathlib import Path
from typing import Iterable, Optional

from .. import stopwords as qc_stopwords

logger = logging.getLogger(__name__)

# A token is a run of letters/digits, keeping intra-word hyphens
# (porte-monnaie). Intra-word apostrophes are split afterwards (elisions:
# l'homme -> l, homme), so elided stopwords are filtered out and lexical
# forms are counted separately.
TOKEN_RE = re.compile(r"[^\W_]+(?:['\u2019\-][^\W_]+)*", re.UNICODE)
# Apostrophes (straight and typographic) used to split elisions.
APOSTROPHE_RE = re.compile(r"['\u2019]")
# French words written with an apostrophe that are not elisions: kept whole
KEEP_APOSTROPHE = frozenset({"aujourd'hui", "quelqu'un", "quelqu'une", "prud'homme", "prud'hommes",
                             "presqu'île", "presqu'îles"})

# Light suffix lists, longest first. Only stripped when the remaining stem is
# at least 4 characters long.
FR_SUFFIXES = (
    "ements", "ement", "ations", "ation", "atrices", "atrice", "ateurs", "ateur",
    "tions", "tion", "ences", "ence", "ments", "ment", "ités", "ité",
    "ives", "ive", "ifs", "if", "euses", "euse", "eux", "ants", "ant",
    "ées", "ée", "és", "é", "ers", "er", "ir", "re", "s",
)
EN_SUFFIXES = ("ing", "ed", "es", "s")
STEMMING_LANGUAGES = ("fr", "en")
LEMMATIZATION_LANGUAGES = ("fr", "en", "de", "es", "it", "pt")
# tokens whose dictionary lemma would change their meaning ("sí" means yes, not "él")
LEMMA_EXCEPTIONS = {"es": {"sí": "sí", "muy": "muy"}}
_lemma_cache = {}
_dictionary_lock = threading.Lock()
_loaded_dictionaries = set()


def _simplemma():
    from .vendor import simplemma
    return simplemma


def lemmatizer_available() -> bool:
    """True when the included simplemma can be loaded (it needs Python's lzma module). """

    try:
        _simplemma()
    except ImportError:
        return False
    return True


def _load_dictionary(language: str):
    """Load a language dictionary once; the first load takes a few seconds. """

    if language in _loaded_dictionaries:
        return
    with _dictionary_lock:
        if language not in _loaded_dictionaries:
            _simplemma().lemmatize("a", lang=language)
            _loaded_dictionaries.add(language)


def preload_lemmatizer(language: str):
    """Load the dictionary of a language in a background thread, so the first
    analysis does not wait for it. """

    if language not in LEMMATIZATION_LANGUAGES or language in _loaded_dictionaries:
        return

    def load():
        try:
            _load_dictionary(language)
        except Exception as err:
            logger.debug("lemmatizer preload failed for %s: %s", language, err)

    threading.Thread(target=load, daemon=True).start()


def lemmatization_available(language: str) -> bool:
    return language in LEMMATIZATION_LANGUAGES and lemmatizer_available()


def stemming_available(language: str) -> bool:
    return language in STEMMING_LANGUAGES


def lemmatize_token(token: str, language: str) -> str:
    """Dictionary form of a token (simplemma), or the token itself when the
    language or the package is not available. Results are cached. """

    key = (language, token)
    if key in _lemma_cache:
        return _lemma_cache[key]
    lemma = LEMMA_EXCEPTIONS.get(language, {}).get(token, token)
    if language in LEMMATIZATION_LANGUAGES and token not in LEMMA_EXCEPTIONS.get(language, {}):
        try:
            _load_dictionary(language)
            lemma = _simplemma().lemmatize(token, lang=language).lower() or token
        except ImportError:
            pass
        except Exception as err:  # unexpected token or dictionary error
            logger.debug("lemmatization failed for %r: %s", token, err)
    _lemma_cache[key] = lemma
    return lemma


def tokenize(text: str, lowercase: bool = True) -> list:
    """Split a text into tokens (formes).

    Args:
        text: raw text
        lowercase: lowercase the tokens
    Returns:
        List of tokens; punctuation is removed, intra-word hyphens are kept
        and apostrophes split the word (l'homme -> l, homme).
    """

    tokens = TOKEN_RE.findall(text if text else "")
    split = []
    for token in tokens:
        straight = token.replace("\u2019", "'")
        if straight.lower() in KEEP_APOSTROPHE:
            split.append(straight)
            continue
        split.extend(part for part in APOSTROPHE_RE.split(token) if part)
    if lowercase:
        split = [token.lower() for token in split]
    return split


def load_stopwords(language: str = "fr", extra_words: Optional[Iterable[str]] = None,
                   custom_path: Optional[str] = None) -> set:
    """Stopwords for a language: built-in ISO list (qualcoder.stopwords) plus
    extra words and an optional editable custom file (one word per line,
    '#' starts a comment).

    Args:
        language: 2-letter ISO code ("fr", "en", "de", "es", ...)
        extra_words: additional words to remove
        custom_path: path of an editable stopword file, or None
    Returns:
        Set of stopwords.
    """

    words = set()
    builtin = getattr(qc_stopwords, language, "") or ""
    words.update(word for word in builtin.split() if word)
    if extra_words:
        words.update(str(word).strip().lower() for word in extra_words if str(word).strip())
    if custom_path:
        path = Path(custom_path)
        if path.is_file():
            with open(path, encoding="utf-8") as file_:
                for line in file_:
                    line = line.split("#", 1)[0].strip().lower()
                    if line:
                        words.add(line)
        else:
            logger.warning("Custom stopwords file not found: %s", custom_path)
    return words


def light_stem(token: str, language: str = "fr") -> str:
    """Light stemming by suffix stripping (no heavy NLP dependency).

    Only one suffix is stripped, and only when the remaining stem is at least
    4 characters long. Unknown languages are returned unchanged.
    """

    if language == "fr":
        suffixes = FR_SUFFIXES
    elif language == "en":
        suffixes = EN_SUFFIXES
    else:
        return token
    for suffix in suffixes:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    return token


def normalize_tokens(tokens: list, stopwords: Optional[set] = None, stem: bool = False,
                     language: str = "fr") -> list:
    """Apply stopword removal and optional light stemming to tokens. """

    stopwords = stopwords or set()
    normalized = []
    for token in tokens:
        if token in stopwords:
            continue
        if stem:
            token = light_stem(token, language)
        normalized.append(token)
    return normalized


def segment_tokens(text: str, language: str = "fr", lowercase: bool = True,
                   stopwords: Optional[set] = None, stem: bool = False, lemmatize: bool = False) -> list:
    """Full normalisation pipeline for one segment text: tokenize then normalize. """

    if lemmatize:
        return [form for form, is_function in segment_forms(text, language, lowercase, stopwords, stem, lemmatize)
                if not is_function]
    return normalize_tokens(tokenize(text, lowercase=lowercase), stopwords=stopwords,
                            stem=stem, language=language)


def segment_forms(text: str, language: str = "fr", lowercase: bool = True, stopwords: Optional[set] = None,
                  stem: bool = False, lemmatize: bool = False) -> list:
    """Every token of a segment as (form, is_function_word), keeping the function
    words so they can become supplementary forms. A token is a function word
    when it, or its lemma, is in stopwords, or when it is a number.
    Lemmatization wins over stemming. """

    stopwords = stopwords or set()
    forms = []
    for token in tokenize(text, lowercase=lowercase):
        form = token
        if lemmatize:
            form = lemmatize_token(token, language)
        elif stem:
            form = light_stem(token, language)
        forms.append((form, token in stopwords or form in stopwords or token.isdigit()))
    return forms
