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

Authors: Colin Curtain C, Kai Dröge, Justin Missaghieh--Poncet, Lorenzo Salomón
https://github.com/ccbogel/QualCoder
https://qualcoder.wordpress.com/
https://qualcoder-org.github.io
https://qualcoder.org/

Codings, annotations, case links and memo quotes of a text file follow the edits made to its text.
Used by the text editors of Code Text, Manage Files and the A/V transcript.
"""

import logging
import sqlite3

import diff_match_patch

from .manage_memos import rename_memo_links, segment_link_memo_id
from .memo import move_quotes_of_file, record_quote_move
from .select_linked_coded import delete_links_of_removed_segments, linked_ids_without_segment, move_segment_links

SPAN_TABLES = (("code_text", "ctid"), ("annotation", "anid"), ("case_text", "id"))

logger = logging.getLogger(__name__)


def _diff_steps(diff_list):
    """ [op, length] of a diff_match_patch diff, all that is needed to move positions. """

    return [[op, len(data)] for op, data in diff_list]


def _shift_spans(steps, groups):
    """ Shift, extend or shrink spans along a diff. A span whose text is all deleted gets newpos0 None.
    Args:
        steps : [op, length] of the diff from the previous to the new text
        groups : (spans, on_drop, keep_start_anchor, keep_end_anchor); spans are dicts with pos0, newpos0,
            newpos1; on_drop(span) is called for each dropped span
    """

    old_length = sum(length for op, length in steps if op != 1)
    old_pos = 0
    pos = 0
    for op, length in steps:
        if op == 0:
            pos += length
            old_pos += length
            continue
        if op == 1:
            at_end = old_pos == old_length
            for spans, _on_drop, keep_start_anchor, keep_end_anchor in groups:
                for c in spans:
                    if c['newpos0'] is None:
                        continue
                    if c['newpos0'] >= pos:
                        c['newpos0'] += length
                        c['newpos1'] += length
                        if keep_start_anchor and c['pos0'] == 0:
                            c['newpos0'] = 0
                    elif c['newpos0'] < pos < c['newpos1'] or \
                            (keep_end_anchor and at_end and c['newpos1'] == pos):
                        c['newpos1'] += length
            pos += length
            continue
        # Delete [pos, pos + length)
        for spans, on_drop, _start, _end in groups:
            for c in spans:
                if c['newpos0'] is None:
                    continue
                if c['newpos0'] >= pos + length:
                    c['newpos0'] -= length
                    c['newpos1'] -= length
                elif c['newpos0'] >= pos:
                    if c['newpos1'] <= pos + length:
                        on_drop(c)
                        c['newpos0'] = None
                    else:
                        c['newpos0'] = pos
                        c['newpos1'] -= length
                elif c['newpos1'] > pos:
                    c['newpos1'] -= min(c['newpos1'], pos + length) - pos
        old_pos += length


def shift_spans_for_text_diff(diff_list, codings, annotations, case_links):
    """ Make the spans follow an edit of the file text.
    Inserts inside a span extend it, deletes shrink it, and a span whose text is all deleted
    gets newpos0 None. Spans starting at 0 absorb text typed at the start, and case links
    reaching the end absorb text appended at the end.
    Args:
        diff_list : diff_match_patch diff_main output, from the previous to the new text
        codings, annotations, case_links : lists of dicts with pos0, newpos0, newpos1, changed in place
    Returns:
        SQL statements deleting the dropped spans
    """

    deletions = []
    _shift_spans(_diff_steps(diff_list), (
        (codings, lambda c: deletions.append(f"delete from code_text where ctid={c['ctid']}"), True, False),
        (annotations, lambda c: deletions.append(f"delete from annotation where anid={c['anid']}"), False, False),
        (case_links, lambda c: deletions.append(f"delete from case_text where id={c['id']}"), True, True)))
    return deletions


def new_quote_span(steps, start, end):
    """ (start, end) of a quoted text after the edit given by steps, or None when its text is gone. """

    quote = {'pos0': start, 'newpos0': start, 'newpos1': end}
    _shift_spans(steps, (([quote], lambda c: None, False, False),))
    if quote['newpos0'] is None:
        return None
    return quote['newpos0'], quote['newpos1']


def move_file_quotes(app, fid, old_text, new_text):
    """ Quotes of the file in memos and journals, stored or open in an editor, follow the change from
    old_text to new_text. Does not commit.
    Returns:
        the names of the changed tables
    """

    if old_text == new_text:
        return set()
    steps = _diff_steps(diff_match_patch.diff_match_patch().diff_main(old_text, new_text))
    try:
        record_quote_move(app, fid, steps)
        return move_quotes_of_file(app, fid, lambda start, end: new_quote_span(steps, start, end))
    except sqlite3.OperationalError as err:  # e.g. a memo table missing in an old project
        logger.warning(f"Memo quotes of file {fid} not moved: {err}")
        return set()


def save_text_spans(app, fid, text, deletions, codings, annotations, case_links):
    """ Store the spans and memo quotes of an edited text file. Call it before the new text is stored,
    in the same transaction. Does not commit.
    Moved rows are parked at negative positions first, so the unique indexes only see the
    final positions. A coding or annotation that becomes identical to another one is merged
    into it. Links of the removed codings to other coded segments are deleted.
    Args:
        app : App class
        fid : file id
        text : String, the new text
        deletions : SQL statements from shift_spans_for_text_diff
        codings, annotations, case_links : lists of dicts with pos0, pos1, newpos0, newpos1
    Returns:
        names of the changed tables besides source, code_text, annotation and case_text
    """

    cur = app.conn.cursor()
    cur.execute("select fulltext from source where id=?", [fid])
    row = cur.fetchone()
    old_text = row[0] if row is not None and row[0] is not None else ""
    links_without_segment = linked_ids_without_segment(app, 'ctid')
    for sql in deletions:
        cur.execute(sql)
    to_write = []
    for (table, key), spans in zip(SPAN_TABLES, (codings, annotations, case_links)):
        for c in spans:
            if c['newpos0'] is None:
                continue
            if c['newpos1'] > len(text):  # '>': pos1 == len is a valid end-spanning case
                cur.execute(f"delete from {table} where {key}=?", [c[key]])
                continue
            moved = c['newpos0'] != c['pos0'] or c['newpos1'] != c['pos1']
            if moved:
                cur.execute(f"update {table} set pos0=?, pos1=? where {key}=?", [-c[key], -c[key], c[key]])
            if moved or table == "code_text":  # seltext follows edits inside a coding
                to_write.append((table, key, c))
    changed = set()
    for table, key, c in to_write:
        try:
            if table == "code_text":
                cur.execute("update code_text set pos0=?, pos1=?, seltext=? where ctid=?",
                            [c['newpos0'], c['newpos1'], text[c['newpos0']:c['newpos1']], c['ctid']])
            else:
                cur.execute(f"update {table} set pos0=?, pos1=? where {key}=?",
                            [c['newpos0'], c['newpos1'], c[key]])
        except sqlite3.IntegrityError:
            changed |= _merge_into_identical(app, table, key, c)
    if delete_links_of_removed_segments(app, 'ctid', links_without_segment):
        changed.add('coded_links')
    changed |= move_file_quotes(app, fid, old_text, text)
    return sorted(changed - {'source', 'code_text', 'annotation', 'case_text'})


def _merge_into_identical(app, table, key, span):
    """ The span now matches another coding of the same code and coder, or another annotation of the same
    coder. Move its memo, importance, audio link, links and graph items there, then delete it.
    Returns:
        the names of the other changed tables
    """

    cur = app.conn.cursor()
    changed = set()
    columns = ("cid", "fid", "owner") if table == "code_text" else ("fid", "owner")
    cur.execute(f"select memo, {', '.join(columns)} from {table} where {key}=?", [span[key]])
    row = cur.fetchone()
    if row is not None:
        memo, *identity = row
        conditions = " and ".join(f"{column}=?" for column in columns)
        cur.execute(f"select {key}, memo from {table} where pos0=? and pos1=? and {conditions}",
                    [span['newpos0'], span['newpos1'], *identity])
        kept = cur.fetchone()
        if kept is not None:
            kept_id, kept_memo = kept
            if memo and memo not in (kept_memo or "").split("\n\n"):
                cur.execute(f"update {table} set memo=? where {key}=?",
                            [f"{kept_memo}\n\n{memo}" if kept_memo else memo, kept_id])
            if table == "code_text":
                cur.execute("update code_text set important=1 where ctid=? and exists "
                            "(select 1 from code_text where ctid=? and important=1)", [kept_id, span[key]])
                cur.execute("update code_text set avid=(select avid from code_text where ctid=?) "
                            "where ctid=? and avid is null", [span[key], kept_id])
                for column in ("ctid", "memo_ctid"):
                    cur.execute(f"update gr_free_text_item set {column}=? where {column}=?", [kept_id, span[key]])
                    if cur.rowcount:
                        changed.add('gr_free_text_item')
                for old_ends, new_ends in move_segment_links(app, 'ctid', span[key], kept_id):
                    rename_memo_links(app, 'segment_link', segment_link_memo_id(*old_ends),
                                      segment_link_memo_id(*new_ends))
                    changed |= {'coded_links', 'memo_links'}
            rename_memo_links(app, 'coded_text' if table == "code_text" else 'annotation', span[key], kept_id)
            changed.add('memo_links')
    cur.execute(f"delete from {table} where {key}=?", [span[key]])
    return changed
