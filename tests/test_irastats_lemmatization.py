# -*- coding: utf-8 -*-

"""Unit tests for lemmatization, function words, hypergeometric specificities and
the Reinert classified share (qualcoder.irastats, no GUI)."""

import os
import tempfile
import unittest

from scipy.stats import hypergeom

from qualcoder.irastats.descstats import descendant_statistics, frequency_rows
from qualcoder.irastats.function_words import FUNCTION_WORDS, load_function_words
from qualcoder.irastats.lexicon import build_lexical_table
from qualcoder.irastats.reinert import reinert_classification
from qualcoder.irastats.report_html import statistics_html
from qualcoder.irastats.specificites import hypergeometric_p, specificities
from qualcoder.irastats.text import (
    lemmatize_token,
    lemmatizer_available,
    segment_forms,
    stemming_available,
)

HAS_SIMPLEMMA = lemmatizer_available()


class TestIncludedLemmatizer(unittest.TestCase):

    def test_included_copy_has_the_six_languages(self):
        from qualcoder.irastats.vendor.simplemma.strategies.dictionaries import dictionary_factory
        self.assertEqual(sorted(dictionary_factory.SUPPORTED_LANGUAGES), ["de", "en", "es", "fr", "it", "pt"])

    def test_preload_then_lemmatize(self):
        from qualcoder.irastats.text import preload_lemmatizer
        preload_lemmatizer("es")
        self.assertEqual(lemmatize_token("dormíamos", "es"), "dormir")


class TestFunctionWords(unittest.TestCase):

    def test_spanish_list_keeps_content_words_out(self):
        for word in ("trabajo", "trabajar", "tiempo", "país", "días", "empleo", "sí", "no", "vía"):
            self.assertNotIn(word, FUNCTION_WORDS["es"])
        for word in ("el", "de", "que", "haber", "fue", "estaba", "nosotros"):
            self.assertIn(word, FUNCTION_WORDS["es"])

    def test_every_listed_language(self):
        for language in ("es", "fr", "en", "pt", "it", "de"):
            self.assertGreater(len(FUNCTION_WORDS[language]), 100)
        self.assertEqual(load_function_words("xx"), set())

    def test_custom_file_and_extra_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "extra.txt")
            with open(path, "w", encoding="utf-8") as file_:
                file_.write("entonces  # filler\n\nbueno\n")
            words = load_function_words("es", extra_words=["Pues"], custom_path=path)
        self.assertTrue({"entonces", "bueno", "pues", "el"} <= words)


class TestSegmentForms(unittest.TestCase):

    def test_function_words_and_numbers_are_flagged(self):
        forms = segment_forms("El trabajo de 2019", language="es", stopwords={"el", "de"})
        self.assertEqual(forms, [("el", True), ("trabajo", False), ("de", True), ("2019", True)])

    def test_elision_pieces_are_supplementary(self):
        # the tokenizer splits elisions at the apostrophe; the pieces must not become active forms
        cases = {"fr": ("L'homme n'est pas là, c'est jusqu'à demain", {"homme", "pas", "là", "demain"}),
                 "en": ("I don't think it's John's car", {"think", "john", "car"}),
                 "it": ("dell'acqua e l'anno", {"acqua", "anno"})}
        for language, (text, active) in cases.items():
            forms = segment_forms(text, language=language, stopwords=load_function_words(language))
            self.assertEqual({form for form, is_function in forms if not is_function}, active, language)

    def test_stemming_languages(self):
        self.assertTrue(stemming_available("fr"))
        self.assertFalse(stemming_available("es"))

    @unittest.skipUnless(HAS_SIMPLEMMA, "no lzma module in this Python")
    def test_lemmatization(self):
        self.assertEqual(lemmatize_token("trabajamos", "es"), "trabajar")
        self.assertEqual(lemmatize_token("niños", "es"), "niño")
        self.assertEqual(lemmatize_token("sí", "es"), "sí")  # not "él"
        self.assertEqual(lemmatize_token("palabra", "xx"), "palabra")
        forms = segment_forms("Estábamos trabajando", language="es", stopwords={"estar"}, lemmatize=True)
        self.assertEqual(forms, [("estar", True), ("trabajar", False)])


SEGMENTS = [
    {"text": "El trabajo en la obra. Trabajamos de noche en la obra.", "variables": {"g": "a"}},
    {"text": "La familia espera en la casa. La familia manda fotos.", "variables": {"g": "b"}},
]


class TestSupplementaryForms(unittest.TestCase):

    def test_function_words_counted_but_not_active(self):
        removed = build_lexical_table(SEGMENTS, language="es")
        kept = build_lexical_table(SEGMENTS, language="es", function_words="supplementary")
        removed_total = descendant_statistics(removed)["total_occurrences"]
        kept_stats = descendant_statistics(kept)
        self.assertGreater(kept_stats["total_occurrences"], removed_total)
        self.assertIn("la", kept.supplementary_forms)
        self.assertNotIn("la", kept.active_forms)
        # "trabajo" is a content word, so it stays active (the general list drops it)
        self.assertIn("trabajo", kept.active_forms)
        self.assertNotIn("trabajo", removed.forms)

    def test_frequency_rows_with_type(self):
        table = build_lexical_table(SEGMENTS, language="es", function_words="supplementary")
        rows = frequency_rows(descendant_statistics(table), with_type=True)
        types = {row[0]: row[3] for row in rows}
        self.assertEqual(types["la"], "supplementary")
        self.assertEqual(types["familia"], "active")

    @unittest.skipUnless(HAS_SIMPLEMMA, "no lzma module in this Python")
    def test_lemmas_merge_forms(self):
        table = build_lexical_table(SEGMENTS, language="es", function_words="supplementary", lemmatize=True)
        self.assertIn("trabajar", table.active_forms)
        self.assertNotIn("trabajamos", table.forms)


class TestHypergeometricSpecificities(unittest.TestCase):

    def test_p_value_matches_scipy(self):
        # 6 of the 8 occurrences of a form fall in a part of 20 out of 100 occurrences
        self.assertAlmostEqual(hypergeometric_p(6, 8, 20, 100), float(hypergeom.sf(5, 100, 8, 20)))
        self.assertAlmostEqual(hypergeometric_p(0, 8, 50, 100), float(hypergeom.cdf(0, 100, 8, 50)))

    def test_signed_score_and_report(self):
        table = build_lexical_table(SEGMENTS, language="es", function_words="supplementary")
        results = specificities(table, "g", p_threshold=None, method="hypergeometric")
        row = next(r for r in results if r["forme"] == "familia" and r["modalite"] == "b")
        self.assertEqual(row["signe"], 1)
        self.assertGreater(row["valeur"], 0)
        self.assertNotIn("la", {r["forme"] for r in results})  # supplementary forms are not tested
        html = statistics_html(descendant_statistics(table, variable="g"), results, variable="g",
                               p_threshold=1.0, method="hypergeometric")
        self.assertIn("hypergeometric (Lafon)", html)


class TestReinertClassifiedShare(unittest.TestCase):

    def test_units_without_active_forms_stay_unclassified(self):
        texts = ["chat chien os patte", "chat chien os", "voiture route moteur roue", "voiture route moteur",
                 "chat chien patte", "voiture moteur roue", "le la les", "de du des"]
        segments = [{"text": text, "variables": {}} for text in texts]
        table = build_lexical_table(segments, language="fr", min_freq=2, function_words="supplementary")
        result = reinert_classification(table, max_classes=4, min_class_size=2)
        self.assertEqual(result["class_of_uci"][6:], [0, 0])
        self.assertEqual(result["n_classified"], 6)
        self.assertAlmostEqual(result["classified_percent"], 75.0)
        self.assertEqual(sum(cls["size"] for cls in result["classes"]), 6)
        self.assertEqual(len(result["ca"]["col_labels"]), result["n_classes"])


if __name__ == "__main__":
    unittest.main()
