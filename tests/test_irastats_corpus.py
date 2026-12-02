# -*- coding: utf-8 -*-

"""Unit tests for qualcoder.irastats.corpus (pure Python, no GUI)."""

import sqlite3
import unittest

from qualcoder.irastats.corpus import (
    available_variables,
    build_case_segments,
    build_coded_segments,
    build_document_segments,
    build_segments,
    count_overlapping_segments,
    variable_values,
)


SCHEMA = """
CREATE TABLE source (id integer primary key, name text, fulltext text, mediapath text);
CREATE TABLE code_name (cid integer primary key, name text);
CREATE TABLE code_text (ctid integer primary key, cid integer, fid integer, seltext text,
                        pos0 integer, pos1 integer, owner text);
CREATE TABLE cases (caseid integer primary key, name text);
CREATE TABLE case_text (id integer primary key, caseid integer, fid integer, pos0 integer, pos1 integer);
CREATE TABLE attribute (attrid integer primary key, name text, attr_type text, value text, id integer);
"""


def make_conn():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    conn.executescript("""
        INSERT INTO source VALUES (1, 'doc1.txt', 'le chat mange. le chien dort.', NULL);
        INSERT INTO source VALUES (2, 'doc2.txt', 'le poisson nage.', 'docs:pdf');
        INSERT INTO code_name VALUES (1, 'alpha'), (2, 'beta');
        INSERT INTO code_text VALUES (1, 1, 1, 'le chat mange', 0, 14, 'bob'),
                                (2, 2, 1, 'le chat mange', 0, 14, 'bob'),
                                (3, 1, 2, 'le poisson', 0, 10, 'bob');
        INSERT INTO cases VALUES (1, 'caseA'), (2, 'caseB');
        INSERT INTO case_text VALUES (1, 1, 1, 0, 20), (2, 2, 1, 0, 20);
        INSERT INTO attribute VALUES (1, 'lang', 'file', 'fr', 1);
        INSERT INTO attribute VALUES (2, 'sexe', 'case', 'F', 1);
        INSERT INTO attribute VALUES (3, 'sexe', 'case', 'M', 2);
    """)
    return conn


class TestBuildCodedSegments(unittest.TestCase):

    def setUp(self):
        self.conn = make_conn()

    def tearDown(self):
        self.conn.close()

    def test_segments_grouped_by_location(self):
        segments = build_coded_segments(self.conn)
        self.assertEqual(len(segments), 2)
        first = segments[0]
        self.assertEqual(first["kind"], "coded")
        self.assertEqual(first["document"], "doc1.txt")
        self.assertEqual(first["text"], "le chat mange")
        self.assertEqual(sorted(first["codes"]), ["alpha", "beta"])
        self.assertEqual(first["variables"]["code"], "alpha + beta")

    def test_case_and_attributes_attached(self):
        segments = build_coded_segments(self.conn)
        first = segments[0]
        self.assertEqual(first["case"], "caseA")
        self.assertEqual(first["variables"]["case"], "caseA")
        self.assertEqual(first["variables"]["file:lang"], "fr")
        self.assertEqual(first["variables"]["case:sexe"], "F")
        # Segment of doc2 is not in any case
        second = segments[1]
        self.assertEqual(second["case"], "")
        self.assertNotIn("case:sexe", second["variables"])

    def test_file_filter(self):
        segments = build_coded_segments(self.conn, file_ids=[2])
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["document"], "doc2.txt")

    def test_code_filter(self):
        segments = build_coded_segments(self.conn, code_ids=[2])
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["codes"], ["beta"])

    def test_case_filter(self):
        # caseA covers doc1 only, so the doc2 segment is excluded
        segments = build_coded_segments(self.conn, case_ids=[1])
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["document"], "doc1.txt")

    def test_case_filter_picks_the_selected_case_attributes(self):
        # doc1 belongs to both caseA and caseB: selecting only caseB must attach
        # caseB and its attributes, not caseA's
        segments = build_coded_segments(self.conn, case_ids=[2])
        self.assertEqual(segments[0]["case"], "caseB")
        self.assertEqual(segments[0]["variables"]["case:sexe"], "M")
        self.assertNotIn("caseA", str(segments[0]["variables"]))
        # without a filter, the first case by caseid wins (caseA)
        segments = build_coded_segments(self.conn)
        self.assertEqual(segments[0]["case"], "caseA")
        self.assertEqual(segments[0]["variables"]["case:sexe"], "F")

    def test_owner_filter(self):
        segments = build_coded_segments(self.conn, owner="nobody")
        self.assertEqual(segments, [])

    def test_owner_list_filter(self):
        self.conn.execute("INSERT INTO code_text VALUES (4, 1, 1, 'le chien dort', 15, 28, 'ann')")
        self.assertEqual(len(build_coded_segments(self.conn)), 3)
        segments = build_coded_segments(self.conn, owner=["ann"])
        self.assertEqual([s["text"] for s in segments], ["le chien dort"])
        self.assertEqual(len(build_coded_segments(self.conn, owner=["ann", "bob"])), 3)

    def test_same_span_by_two_coders_listed_once(self):
        self.conn.execute("INSERT INTO code_text VALUES (4, 1, 1, 'le chat mange', 0, 14, 'ann')")
        segments = build_coded_segments(self.conn)
        self.assertEqual(len(segments), 2)
        self.assertEqual(sorted(segments[0]["codes"]), ["alpha", "beta"])


class TestBuildDocumentSegments(unittest.TestCase):

    def setUp(self):
        self.conn = make_conn()

    def tearDown(self):
        self.conn.close()

    def test_documents(self):
        segments = build_document_segments(self.conn)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]["kind"], "document")
        self.assertEqual(segments[0]["text"], "le chat mange. le chien dort.")
        self.assertEqual(segments[0]["variables"]["file:lang"], "fr")

    def test_documents_file_filter(self):
        segments = build_document_segments(self.conn, file_ids=[2])
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["document"], "doc2.txt")

    def test_build_segments_include_documents(self):
        coded = build_segments(self.conn)
        self.assertEqual(len(coded), 2)
        all_segments = build_segments(self.conn, include_documents=True)
        self.assertEqual(len(all_segments), 4)
        self.assertEqual({s["kind"] for s in all_segments}, {"coded", "document"})


class TestBuildCaseSegments(unittest.TestCase):

    def setUp(self):
        self.conn = make_conn()
        self.conn.execute("UPDATE case_text SET pos0 = 15, pos1 = 29 WHERE id = 2")

    def tearDown(self):
        self.conn.close()

    def test_case_texts(self):
        segments = build_case_segments(self.conn, [2])
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["kind"], "case")
        self.assertEqual(segments[0]["text"], "le chien dort.")
        self.assertEqual(segments[0]["variables"]["case"], "caseB")
        self.assertEqual(segments[0]["variables"]["case:sexe"], "M")
        self.assertEqual(segments[0]["variables"]["file:lang"], "fr")

    def test_overlapping_ranges_of_one_case_are_merged(self):
        self.conn.execute("INSERT INTO case_text VALUES (3, 2, 1, 20, 29)")
        self.conn.execute("INSERT INTO case_text VALUES (4, 1, 1, 10, 25)")
        segments = build_case_segments(self.conn, [1, 2])
        self.assertEqual([(s["case"], s["pos0"], s["pos1"]) for s in segments],
                         [("caseA", 0, 25), ("caseB", 15, 29)])
        self.assertEqual(segments[1]["text"], "le chien dort.")

    def test_case_texts_file_filter_and_empty_selection(self):
        self.assertEqual(build_case_segments(self.conn, [1, 2], file_ids=[2]), [])
        self.assertEqual(build_case_segments(self.conn, []), [])


class TestOverlappingSegments(unittest.TestCase):

    def test_count(self):
        segments = [
            {"fid": 1, "pos0": 0, "pos1": 10},
            {"fid": 1, "pos0": 5, "pos1": 8},
            {"fid": 1, "pos0": 10, "pos1": 20},
            {"fid": 2, "pos0": 5, "pos1": 8},
        ]
        self.assertEqual(count_overlapping_segments(segments), 2)
        self.assertEqual(count_overlapping_segments([]), 0)


class TestVariables(unittest.TestCase):

    def setUp(self):
        self.conn = make_conn()

    def tearDown(self):
        self.conn.close()

    def test_variable_values(self):
        segments = build_coded_segments(self.conn)
        self.assertEqual(variable_values(segments, "document"), ["doc1.txt", "doc2.txt"])
        self.assertEqual(variable_values(segments, "code"), ["alpha + beta", "alpha"])
        self.assertEqual(variable_values(segments, "missing"), ["", ""])

    def test_available_variables(self):
        segments = build_coded_segments(self.conn)
        self.assertEqual(available_variables(segments), ["case", "case:sexe", "code", "document", "file:lang"])


if __name__ == "__main__":
    unittest.main()
