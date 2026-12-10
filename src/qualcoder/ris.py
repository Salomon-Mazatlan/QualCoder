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
"""

import datetime
import logging
from pathlib import Path
import re
import rispy
import sqlite3
from PyQt6 import QtWidgets

from .helpers import select_file_to_open
from .manage_references_import import ATTACHMENT_TAGS, existing_reference_signatures, \
    import_progress_dialog, reference_signature
from .text_decoding import decode_text_with_best_encoding

logger = logging.getLogger(__name__)

country_names = [
    "Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Antigua & Deps", "Argentina", "Armenia", "Australia",
    "Austria", "Azerbaijan", "Bahamas", "Bahrain", "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin",
    "Bhutan", "Bolivia", "Bosnia Herzegovina", "Botswana", "Brazil", "Brunei", "Bulgaria", "Burkina", "Burundi",
    "Cambodia", "Cameroon", "Canada", "Cape Verde", "Central African Republic", "Chad", "Chile", "China", "Colombia",
    "Comoros","Congo", "Costa Rica", "Croatia", "Cuba", "Cyprus", "Czech Republic", "Denmark", "Djibouti", "Dominica",
    "Dominican Republic", "East Timor", "Ecuador", "Egypt", "El Salvador", "Equatorial Guinea", "Eritrea", "Estonia",
    "Ethiopia", "Fiji", "Finland", "France", "Gabon", "Gambia", "Georgia", "Germany", "Ghana", "Greece", "Grenada",
    "Guatemala", "Guinea", "Guinea-Bissau", "Guyana", "Haiti", "Honduras", "Hungary", "Iceland", "India", "Indonesia",
    "Iran", "Iraq", "Ireland", "Israel", "Italy", "Ivory Coast", "Jamaica", "Japan", "Jordan", "Kazakhstan", "Kenya",
    "Kiribati", "North Korea", "South Korea", "Kosovo", "Kuwait", "Kyrgyzstan", "Laos", "Latvia", "Lebanon", "Lesotho",
    "Liberia", "Libya", "Liechtenstein", "Lithuania", "Luxembourg", "Macedonia", "Madagascar", "Malawi", "Malaysia",
    "Maldives", "Mali", "Malta", "Marshall Islands", "Mauritania", "Mauritius", "Mexico", "Micronesia", "Moldova",
    "Monaco", "Mongolia", "Montenegro", "Morocco", "Mozambique", "Myanmar", "Namibia", "Nauru", "Nepal",
    "Netherlands", "New Zealand", "Nicaragua", "Niger", "Nigeria", "Norway", "Oman", "Pakistan", "Palau", "Panama",
    "Papua New Guinea", "Paraguay", "Peru", "Philippines", "Poland", "Portugal", "Qatar", "Romania",
    "Russian Federation", "Rwanda", "St Kitts & Nevis", "St Lucia", "Saint Vincent & the Grenadines",
    "Samoa", "San Marino", "Sao Tome & Principe", "Saudi Arabia", "Senegal", "Serbia", "Seychelles", "Sierra Leone",
    "Singapore", "Slovakia", "Slovenia", "Solomon Islands", "Somalia", "South Africa", "South Sudan", "Spain",
    "Sri Lanka", "Sudan", "Suriname", "Swaziland", "Sweden", "Switzerland", "Syria", "Taiwan", "Tajikistan",
    "Tanzania", "Thailand", "Togo", "Tonga", "Trinidad & Tobago", "Tunisia", "Turkey", "Turkmenistan", "Tuvalu",
    "Uganda", "Ukraine", "United Arab Emirates", "United Kingdom", "United States", "Uruguay", "Uzbekistan",
    "Vanuatu", "Vatican City", "Venezuela", "Vietnam", "Yemen", "Zambia", "Zimbabwe"]


# Longest first, so 'Papua New Guinea' is matched before 'Guinea'.
COUNTRY_NAMES_LONGEST_FIRST = sorted(country_names, key=len, reverse=True)

REFERENCE_FILE_ATTRIBUTES = {'Ref_Authors': 'character', 'Ref_Title': 'character', 'Ref_Type': 'character',
                             'Ref_Year': 'numeric', 'Ref_Journal': 'character'}


def create_reference_file_attributes(app) -> list[str]:
    """ Create the Ref_ file attributes and their empty value for each file, where missing.
    Shared by the RIS and Zotero imports and by linking a reference to a file.
    Returns the names of the changed tables, for the project event. """

    names = list(REFERENCE_FILE_ATTRIBUTES)
    now_date = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    owner = app.settings['codername']
    changed_tables = []
    cur = app.conn.cursor()
    try:
        cur.execute("select name from attribute_type where name in (?,?,?,?,?)", names)
        existing_types = {row[0] for row in cur.fetchall()}
        new_types = [(name, now_date, owner, "", 'file', REFERENCE_FILE_ATTRIBUTES[name])
                     for name in names if name not in existing_types]
        if new_types:
            cur.executemany("insert into attribute_type (name,date,owner,memo,caseOrFile, valuetype) values(?,?,?,?,?,?)",
                            new_types)
            changed_tables.append('attribute_type')
        cur.execute("select id from source")
        source_ids = [row[0] for row in cur.fetchall()]
        cur.execute("select id, name from attribute where name in (?,?,?,?,?)", names)
        existing_values = set(cur.fetchall())
        placeholders = [(name, source_id, now_date, owner) for source_id in source_ids for name in names
                        if (source_id, name) not in existing_values]
        if placeholders:
            # One batch and one commit, a commit per row is slow on large projects.
            cur.executemany("insert into attribute (name, attr_type, value, id, date, owner) values(?,'file','',?,?,?)",
                            placeholders)
            changed_tables.append('attribute')
        if changed_tables:
            app.conn.commit()
    except sqlite3.Error:
        app.conn.rollback()
        raise
    return changed_tables


def reference_year(value:str) -> str:
    """ Four digit year of a RIS or PubMed date, e.g. '2022 Nov 1' or '2022/11/01/'.
    Returns the stripped value when it has no four digit year. """

    match = re.search(r"\d{4}", value)
    return match.group(0) if match else value.strip()


class Ris:
    """ Load ris list of dictionaries.
        Format RIS to Vancouver or APA for display.
        References in RIS can be poorly created often due to how the researcher created them. """

    app = None
    refs = []

    def __init__(self, app):
        self.app = app

    def get_references(self, selected_ris:int|None=None):
        """ As list of dictionaries with risid and summary.
        Args:
            selected_ris: Integer risid
        """

        self.refs = []
        cur = self.app.conn.cursor()
        if not selected_ris:
            cur.execute("select risid, tag, longtag, value from ris order by risid, rowid")
        else:
            cur.execute("select risid, tag, longtag, value from ris where risid=? order by rowid", [selected_ris])
        # One query for all references, grouped here. A query per reference scans the table each time.
        rows_by_risid = {}
        for row in cur.fetchall():
            rows_by_risid.setdefault(row[0], []).append(row[1:])
        # May be empty if selected_ris is incorrect or no references present
        for risid, ris_result in rows_by_risid.items():
            ref = {'risid': risid}
            details = str(risid) + " "
            jnl_or_secondary_title = ""
            for tpl in ris_result:
                ref[tpl[0]] = tpl[2]
                ref[tpl[1]] = tpl[2]
                details += f"{tpl[0]} - {tpl[1]} - {tpl[2]}\n"
                if tpl[0] == 'JO':
                    jnl_or_secondary_title = tpl[2]
                if jnl_or_secondary_title == "" and tpl[0] == 'JF':
                    jnl_or_secondary_title = tpl[2]
                if jnl_or_secondary_title == "" and tpl[0] == 'T2':
                    jnl_or_secondary_title = tpl[2]
            ref['details'] = details
            ref['journal_or_secondary'] = jnl_or_secondary_title
            # This is use in Manage files display
            ref['journal_vol_issue'] = jnl_or_secondary_title + " "
            # Volume and issue
            volume = None
            issue = None
            ref['volume'] = ""
            ref['issue'] = ""
            for tpl in ris_result:
                if 'VL' in tpl:
                    volume = tpl[2]
                    ref['volume'] = tpl[2]
                if volume is None and 'VO' in tpl:
                    volume = tpl[2]
                    ref['volume'] = tpl[2]
                if 'IS' in tpl:
                    issue = tpl[2]
                    ref['issue'] = tpl[2]
            if volume and issue:
                ref['journal_vol_issue'] += f"{volume} ({issue})"
            # Without these defaults, a reference lacking title or type broke get_data, tooltips
            # and the manager's sorts (KeyError on ref['TI'] / ref['TY']).
            if 'TI' not in ref:
                ref['TI'] = ""
            if 'TY' not in ref:
                ref['TY'] = ""
            if 'PY' not in ref:
                ref['PY'] = ""
            if 'authors' not in ref:
                ref['authors'] = ""
            if 'keywords' not in ref:
                ref['keywords'] = ""
            ref['vancouver'], ref['apa'] = self.format_vancouver_and_apa(ref)
            self.refs.append(ref)

    def format_vancouver_and_apa(self, ref:dict[str,str]):
        """ Format items in list for display as Vancouver style and APA style.
            Vancouver:
            Title.  authors (or editor)
            journal name, year, date, volume, issue, pages
            publisher (and place) issn, url
            APA:
            authors (year). title, journal volume issue (page numbers) URL
        Args:
            ref : Dictionary
         """

        title = ""
        authors = ""
        published_year = ""
        periodical_name = ""
        volume = None
        issue = None
        editor = None
        edition = None
        pages = None
        end_page = None
        publisher = None
        issn = None
        url = None
        doi = None

        # Get the first title based on this order
        for tag in ("TI", "T1", "ST", "TT"):
            try:
                title = ref[tag] if ref[tag].endswith(".") else f"{ref[tag]}."
                title += "\n"
                break
            except KeyError:
                pass
        # Authors
        for tag in ("AU", "A1", "A2", "A3", "A4"):
            try:
                authors += " " + ref[tag]
            except KeyError:
                pass
        if authors != "":
            authors = authors[1:] + "\n"
        # Editor
        if 'ED' in ref:
            editor = f"Editor: {ref['ED']} \n"
        # Publication year
        if 'PY' in ref:
            published_year = ref['PY']
        if published_year == "" and 'Y1' in ref:
            published_year = ref['Y1']
        # Publisher
        if 'PB' in ref:
            publisher = ref['PB']
            if 'PP' in ref:
                publisher += f" {ref['PP']}"
        # ISSN
        if 'SN' in ref:
            issn = f"ISSN: {ref['SN']}"
        # Journal name, T2 tag is often used for this
        for tag in ("JO", "JF", "T2", "JA", "J1", "J2"):
            try:
                if periodical_name == "":
                    periodical_name = f"{ref[tag]} "
                    continue
            except KeyError:
                pass
        # Edition
        if 'ET' in ref:
            edition = ref['ET']
        # Volume and issue
        if 'VL' in ref:
            volume = f" Vol.{ref['VL']}"
        if volume is None and 'VO' in ref:
            volume = " Vol." + ref['VO']
        if 'IS' in ref:
            issue = ref['IS']
        volume_and_or_issue = ""
        if volume and issue:
            volume_and_or_issue = volume + f"({issue}) "
        if volume is None and issue:
            volume_and_or_issue += " " + issue + " "
        if volume_and_or_issue == "" and edition:
            volume_and_or_issue = "Edn. " + edition
        # Pages
        if 'SP' in ref:
            pages = ref['SP']
        if 'EP' in ref:
            end_page = ref['EP']
        if pages and end_page is not None:
            pages += "-" + end_page
        if pages:
            pages = " pp." + pages
            pages = pages.strip()
        # URL
        if 'UR' in ref:
            url = ref['UR']
            if 'Y2' in ref:
                url += f" Accessed: {ref['Y2']}"
        if 'DO' in ref:
            doi = f"doi: {ref['DO']}"

        # Wrap up Vancouver style reference
        vancouver = title + authors
        if editor:
            vancouver += editor
        # Periodicals
        vancouver += periodical_name + published_year + " " + volume_and_or_issue
        if pages:
            vancouver += pages
        vancouver += "\n"
        # Other published
        if publisher:
            vancouver += publisher + " "
        # Extra information
        if issn:
            vancouver += issn + "\n"
        # Links
        if url:
            vancouver += url + "\n"
        if doi:
            vancouver += doi
        # Clean up
        vancouver = vancouver.replace("  ", " ")
        vancouver = vancouver.strip()

        # Wrap up APA style, American Psychological Association reference style v 7
        # authors(year).title, journal volume issue(page numbers) URL
        apa = authors.replace(";", ",")
        if editor:
            apa += editor
        apa += " "
        if published_year != "":
            apa += f"({published_year}). "
        if title != "":
            apa += f"{self.apa_title(title)}"
        if periodical_name != "":
            apa += f"{periodical_name}, "
        if volume_and_or_issue != "":
            apa += f"{volume_and_or_issue}. "
        if pages:
            apa += f"({pages})"
        if url is not None:
            apa += f" {url}"
        if doi is not None:
            apa += f" {doi}"
        # Clean up
        apa = apa.replace(" ,", ",")
        apa = apa.replace(" .", ".")
        apa = apa.replace("  ", " ")
        apa = apa.strip()
        return vancouver, apa

    def apa_title(self, title:str) -> str:
        """ APA 7 Sentence case. And after . : -
         Keep names Titled - not easy to do, but have added country names. """

        if title == "":
            return ""
        text_list = title.split()
        # Ignore the first word, should be sentence case already.
        for i in range(1, len(text_list)):
            # Keep uppercase acronyms as is, and keep Sentence case after . : -
            if len(text_list[i]) > 1 and text_list[i].isupper():
                continue
            if text_list[i - 1][-1] in ('.', ':', '-'):
                text_list[i] = text_list[i].capitalize()
                continue
            text_list[i] = text_list[i].lower()
        apa_title = " ".join(text_list)
        # Find and capitalise country names
        for country_name in COUNTRY_NAMES_LONGEST_FIRST:
            if country_name.lower() in apa_title:
                # Whole words, also with a demonym ending (indian), not inside a word (woman).
                apa_title = re.sub(rf"\b{re.escape(country_name.lower())}(?=(?:n|s|ns|an|ans|ian|ians|i|is)?\b)",
                                   country_name, apa_title)
        return apa_title


class RisImport:
    """ Import an RIS format bibliography and store in database.
    References in RIS can be poorly created often due to how the researcher created them.
    Also, get PubMed Nbib file and convert to RIS to import.

    Create these variables for the sources
    Ref_Type (Type of Reference) – character variable
    Ref_Author (authors list) – character
    Ref_Title – character
    Ref_Year (of publication) – numeric
    Ref_journal
    """

    def __init__(self, app, parent_text_edit, refs_dialog=None):
        """ Args:
            refs_dialog: DialogReferenceManager, used for the preview dialog, duplicate detection
                and attachment import. Without it, everything is imported without asking.
        """

        self.app = app
        self.parent_text_edit = parent_text_edit
        self.refs_dialog = refs_dialog
        self.imported_filepath = ""
        file_path = select_file_to_open(self.app, _('Select RIS or NBIB references file'),
                                        "(*.ris *.RIS *.nbib *.NBIB *.txt)")
        if file_path:
            self.imported_filepath = file_path  # Original path.
            if file_path.lower().endswith(".nbib") or self._is_pubmed_format(file_path):
                file_path = self.nbib_to_ris(file_path)
            self.import_ris_file(file_path)

    def _emit_project_table_changes(self, tables):
        """Notify other open dialogs about changed project tables."""

        if getattr(self.app, "project_events", None) is not None:
            self.app.project_events.emit_table_changes(tables, source=self)

    def create_file_attributes(self):
        """ Creates the attributes for Ref_Authors, Ref_Title, Ref_Type, Ref_Year, Ref_Journal
        and their empty value for each file. """

        changed_tables = create_reference_file_attributes(self.app)
        self.app.delete_backup = False
        if changed_tables:
            self._emit_project_table_changes(changed_tables)

    def import_ris_file(self, filepath):
        """
        Reads the .ris/.nbib file, builds the candidate reference list
        (with reference and attachment duplicate status) and opens the preview dialog to choose
        which to import. Inserts only the chosen ones and links all their PDF/EPUB attachments
        (if requested). A reference may have several attachments (e.g. PDF and EPUB, or two L1
        lines); all of them are imported. List tags: 'A1', 'A2', 'A3', 'A4', 'AU', 'KW', 'N1' #
        authors, KW keywords, N1 Notes longtag is the extended wording of a tag tag_keys is the
        dictionary of 2 char short tag keys (e.g. AU) and the longtag wording
        """

        # List tags: rispy defaults plus the link tags (attachments), so multiple
        # attachments per reference are captured as a list instead of rispy keeping only the first
        # one.
        default_list_tags = getattr(rispy.RisParser, "DEFAULT_LIST_TAGS",
                                    ['A1', 'A2', 'A3', 'A4', 'AU', 'KW', 'N1', 'UR'])
        list_tags = list(default_list_tags) + list(ATTACHMENT_TAGS)
        tag_keys = rispy.TAG_KEY_MAPPING
        longtag_to_tag = dict((v, k) for k, v in tag_keys.items())
        cur = self.app.conn.cursor()
        cur.execute("select max(risid) from ris")
        res = cur.fetchone()
        max_risid = 0
        if res is not None and res[0] is not None:
            max_risid = res[0]
        # File chosen by the user, for the log messages (not the temporary nbib conversion).
        source_filepath = str(self.imported_filepath or filepath)
        ris_text = decode_text_with_best_encoding(filepath, trust_language=False)[0]
        # No blank lines: from the second record on, one right after TY makes rispy fail.
        ris_text = "\n".join(line for line in ris_text.splitlines() if line.strip())
        record_starts = [m.start() for m in re.finditer(r"^TY  -", ris_text, re.MULTILINE)]
        record_ends = [m.start() for m in re.finditer(r"^ER  -", ris_text, re.MULTILINE)]
        # A last record without its ER line would be dropped by rispy.
        if record_starts and (not record_ends or record_starts[-1] > record_ends[-1]):
            ris_text += "\nER  - \n"
            record_ends.append(len(ris_text))
        try:
            entries = rispy.loads(ris_text, list_tags=list_tags)
        except Exception as err:
            # rispy raises KeyError and others on malformed records, e.g. loose text after TY.
            logger.warning(f"References file not parsed: {source_filepath} : {err!r}")
            self.parent_text_edit.append(_("The references file could not be read: ") + source_filepath +
                                         "\n========")
            return
        # rispy drops a record without TY and merges one without ER into the previous record.
        records_in_file = max(len(record_starts), len(record_ends))
        if records_in_file > len(entries):
            self.parent_text_edit.append(_("Incomplete records skipped (no TY or ER line): ") +
                                         str(records_in_file - len(entries)))

        # .ris folder, to resolve relative attachment paths.
        ris_dir = str(Path(self.imported_filepath).parent) if self.imported_filepath \
            else str(Path(filepath).parent)
        existing_sigs = self.project_signatures()
        cur.execute("select lower(name) from source")
        existing_names = set(r[0] for r in cur.fetchall() if r[0] is not None)
        seen_sigs = set()
        seen_attach = set()
        rows = []
        candidates = []  # paralelo a rows: Parallel: (triples, [paths]).
        any_attachment = False
        unresolved = 0  # Cited but missing.

        for entry in entries:
            try:
                del entry['id']
            except KeyError:
                pass
            triples = []  # For the ris table.
            attach_values = []  # Individual attachment values.
            for longtag in entry:
                raw = entry[longtag]
                tag = longtag_to_tag.get(longtag)
                if not tag:
                    continue  # Unknown tag: skip the field.
                # Collect each attachment separately (do not join). Detection is by link TAG, not
                # by long name: Zotero writes PDFs in L1 and EPUBs in L4, whose long name is
                # 'figure'. No extension filter here either: the raw value may carry spaces,
                # description suffixes or URL escapes.
                if tag in ATTACHMENT_TAGS:
                    for v in (raw if isinstance(raw, list) else [raw]):
                        if isinstance(v, str) and v.strip():
                            attach_values.append(v)
                # Join lists for the ris table.
                value = "; ".join(str(x) for x in raw) if isinstance(raw, list) else raw
                if not isinstance(value, str):
                    continue
                triples.append((tag, longtag, value))
            if all(tag == "TY" for tag, _longtag, _value in triples):
                continue  # Nothing but the reference type.
            sig = reference_signature([(t, v) for t, _lt, v in triples])
            ref_dup = bool(sig) and (sig in existing_sigs or sig in seen_sigs)
            if sig:
                seen_sigs.add(sig)
            if not self.refs_dialog and ref_dup:
                continue  # No dialog: skip.
            # Resolve all attachments of the reference (PDF and EPUB), without repeating paths.
            attach_paths = []
            if self.refs_dialog:
                for v in attach_values:
                    p = self.refs_dialog._resolve_attachment_path(v, ris_dir)
                    if p and p not in attach_paths:
                        attach_paths.append(p)
                    elif p is None and not v.strip().strip('"\'').lower().startswith(("http://", "https://")):
                        unresolved += 1  # Web links are not missing files.
            attach_label = ""
            attach_dup = False
            if attach_paths:
                any_attachment = True
                names = [Path(p.replace("\\", "/")).name for p in attach_paths]
                # Label: first name, plus "(+N)" if more
                attach_label = names[0] if len(names) == 1 else f"{names[0]} (+{len(names) - 1})"
                for nm in names:
                    low = nm.lower()
                    if low in existing_names or low in seen_attach:
                        attach_dup = True
                    else:
                        seen_attach.add(low)
            rows.append({"label": self._entry_label(triples), "ref_duplicate": ref_dup,
                         "attachment": attach_label, "attachment_duplicate": attach_dup})
            candidates.append((triples, attach_paths))

        if not rows:
            self.parent_text_edit.append(_("No references found in: ") + source_filepath + "\n========")
            return

        # Preview dialog with checkboxes.
        from .manage_references_import import DialogImportReferences
        dialog = DialogImportReferences(self.app, self.refs_dialog, rows,
                                        allow_attachments=any_attachment, attachments_default=any_attachment)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        selected = sorted(dialog.selected_indices())
        want_attachments = dialog.import_attachments()
        dialog.deleteLater()  # One per import, not kept.
        if not selected:
            self.parent_text_edit.append(_("No references were selected.") + "\n========")
            return
        chosen = [candidates[i] for i in selected]
        self.create_file_attributes()

        # Insert the chosen references, one commit.
        new_entries = 0
        pairs = []  # (risid, [attachment paths]).
        try:
            for triples, attach_paths in chosen:
                max_risid += 1
                for tag, longtag, value in triples:
                    cur.execute("insert into ris (risid,tag,longtag,value) values (?,?,?,?)",
                                [max_risid, tag, longtag, value])
                pairs.append((max_risid, attach_paths))
                new_entries += 1
            self.app.conn.commit()
        except (sqlite3.Error, UnicodeError) as err:
            self.app.conn.rollback()
            logger.warning(f"References import failed: {source_filepath} : {err}")
            self.parent_text_edit.append(_("References not imported: ") + str(err) + "\n========")
            return
        if new_entries > 0:
            self._emit_project_table_changes(['ris'])
        if self.refs_dialog:
            self.refs_dialog.get_data()

        # Link all attachments of each chosen reference if requested; repeated names become
        # numbered copies.
        linked = 0
        failed = 0  # Attachments that could not be read.
        if want_attachments and self.refs_dialog:
            to_link = [(risid, paths) for risid, paths in pairs if paths]
            total = sum(len(paths) for _risid, paths in to_link)
            if total:
                first_name = Path(to_link[0][1][0].replace("\\", "/")).name
                progress = import_progress_dialog(self.refs_dialog, total, first_name)
                done = 0
                try:
                    for risid, paths in to_link:
                        for path_ in paths:
                            QtWidgets.QApplication.processEvents()
                            done += 1
                            progress.setValue(done)
                            progress.setLabelText(Path(path_.replace("\\", "/")).name)
                            fid = self.refs_dialog._import_attachment_file(path_, progress,
                                                                           notify=False)
                            if fid is None:
                                failed += 1
                                continue
                            # Silenced per attachment: one event after the batch
                            self.refs_dialog.link_reference_to_files(risid, fid, notify=False)
                            linked += 1
                finally:
                    # No autoClose: close it, in a finally so a failure midway does not leave the
                    # bar stuck on screen.
                    progress.close()
                    progress.deleteLater()
            if linked > 0 and getattr(self.app, "project_events", None) is not None:
                # One event for the whole attachment batch, not one per file
                self.app.project_events.emit_table_changes(['source', 'attribute'], source=None)
            self.refs_dialog.get_data()

        msg = _("Bibliography loaded from: ") + source_filepath + "\n"
        msg += _("References imported: ") + str(new_entries)
        if want_attachments:
            msg += "\n" + _("Attachments linked: ") + str(linked)
            # What did not make it is reported, instead of vanishing without a trace.
            if failed:
                msg += "\n" + _("Attachments not imported: ") + str(failed)
        if unresolved:
            msg += "\n" + _("Attachment files not found: ") + str(unresolved)
        self.parent_text_edit.append(msg + "\n========")

    def project_signatures(self):
        """
        Signatures already in the project.
        """

        if self.refs_dialog:
            return self.refs_dialog._existing_reference_signatures()
        return existing_reference_signatures(self.app.conn)

    def entry_exists(self, entry):
        """
        Check if this entry already exists in the project. Signature based detection
        (title|year|authors), tolerant to accents, punctuation, case, and to the imported
        reference carrying more or fewer fields than the stored one. The previous version
        required ALL fields to match and ran one query per field, so a single differing datum
        (or an added DOI) made it look new. A reference without a title has no signature and
        counts as new.
        Args:
            entry: dictionary of longtag and value, as returned by rispy
        Returns:
            Boolean
        """

        longtag_to_tag = dict((v, k) for k, v in rispy.TAG_KEY_MAPPING.items())
        pairs = []
        for longtag, raw in entry.items():
            tag = longtag_to_tag.get(longtag)
            if not tag:
                continue
            value = "; ".join(str(x) for x in raw) if isinstance(raw, list) else raw
            if isinstance(value, str):
                pairs.append((tag, value))
        sig = reference_signature(pairs)
        if not sig:
            return False
        return sig in self.project_signatures()

    def _entry_label(self, triples):
        """
        Readable label of a reference (author - title (year)) for the selection dialog.
        """

        tagvals = {}
        for tag, _longtag, value in triples:
            tagvals.setdefault(tag, value)
        title = tagvals.get('TI') or tagvals.get('T1') or _("(untitled)")
        authors = tagvals.get('AU') or tagvals.get('A1') or ""
        year = tagvals.get('PY') or tagvals.get('Y1') or ""
        label = title
        if authors:
            label = authors.split(';')[0].strip() + " - " + label
        if year:
            label += f" ({year})"
        return label

    def _is_pubmed_format(self, filepath):
        """ PubMed format saved with another extension, e.g. .txt. It starts with the PMID line. """

        with open(filepath, "rb") as source_file:
            head = source_file.read(64)
        return head.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n").startswith("PMID- ")

    def _nbib_records(self, nbib_text):
        """ Split PubMed format text into records, each a list of [tag, value] fields.
        A blank line or a PMID line starts a new record. Continuation lines are joined to their
        field. Tags keep the six character nbib form, e.g. 'TI  - '. """

        records = []
        fields = []
        for line in nbib_text.splitlines():
            line = line.rstrip()
            if line == "":
                if fields:
                    records.append(fields)
                    fields = []
            elif line.startswith("      "):
                if fields:
                    fields[-1][1] += " " + line.strip()
            elif line[4:5] == "-":
                tag = line[:4] + "- "
                if tag == "PMID- " and fields:
                    records.append(fields)
                    fields = []
                fields.append([tag, line[6:].strip()])
        if fields:
            records.append(fields)
        return records

    def nbib_to_ris(self, nbib_filepath):
        """ Create a temporary ris file from the PubMed nbib file.
         Stored in .qualcoder """

        nbib_text = decode_text_with_best_encoding(nbib_filepath, trust_language=False)[0]
        ris_lines = []
        for fields in self._nbib_records(nbib_text):
            ris_lines.append("TY  - JOUR")
            doi_found = False
            for nbib_tag, value in fields:
                if nbib_tag == "DP  - ":
                    # Year only in PY, the full PubMed date in DA.
                    year = reference_year(value)
                    ris_lines.append("PY  - " + year)
                    if value != year:
                        ris_lines.append("DA  - " + value)
                elif nbib_tag in ("LID - ", "AID - "):
                    # These also carry pii and other ids, keep the first doi.
                    if value.endswith("[doi]") and not doi_found:
                        ris_lines.append("DO  - " + value[:-5].strip())
                        doi_found = True
                elif nbib_tag in nbib_tags:
                    ris_lines.append(nbib_tags[nbib_tag] + value)
            ris_lines.append("ER  - \n")

        ris_file_path = Path(self.app.confighome) / "temp_nbib_to_ris.ris"
        with open(ris_file_path, "w", encoding="utf-8") as ris_data_file:
            ris_data_file.write("\n".join(ris_lines))
        return str(ris_file_path)


# PubMed nbib to ris reference tags
# DP (date), LID and AID (doi) and continuation lines are converted in nbib_to_ris
nbib_tags = {
            "PMID- ": "ID  - ",  # PubMed ID
            "TI  - ": "TI  - ",  # Title
            "JT  - ": "T2  - ",  # Journal Title
            "TA  - ": "JO  - ",  # Journal Abbreviation
            "AU  - ": "AU  - ",  # Author
            "VI  - ": "VL  - ",  # Volume
            "IP  - ": "IS  - ",  # Issue
            "PG  - ": "SP  - ",  # Start Page
            "AB  - ": "AB  - ",  # Abstract
            "PL  - ": "CY  - ",  # Place of Publication
            "PB  - ": "PB  - ",  # Publisher
            "ED  - ": "ED  - ",  # Editor
            "MH  - ": "KW  - ",  # Keywords
        }
# "FAU - ": "AU  - ",  # Full Author Name - seems superfluous, but might have to review this


# ris reference tags, ordered for common to lesser
ref_types = {
'JOUR': 'Journal',
'BOOK': 'Whole book',
'CHAP': 'Book chapter',
'CPAPER': 'Conference paper',
'THES': 'Thesis/Dissertation',
'RPRT': 'Report',
'NEWS': 'Newspaper',
'WEB': 'Web Page',
'ABST': 'Abstract',
'ADVS': 'Audiovisual material',
'AGGR': 'Aggregated Database',
'ANCIENT': 'Ancient Text',
'ART': 'Art Work',
'BILL': 'Bill',
'BLOG': 'Blog',
'CASE': 'Case',
'CHART': 'Chart',
'CLSWK': 'Classical Work',
'COMP': 'Computer program',
'CONF': 'Conference proceeding',
'CTLG': 'Catalog',
'DATA': 'Data file',
'DBASE': 'Online Database',
'DICT': 'Dictionary',
'EBOOK': 'Electronic Book',
'ECHAP': 'Electronic Book Section',
'EDBOOK': 'Edited Book',
'EJOUR': 'Electronic Article',
'ELEC': 'Electronic Citation',
'ENCYC': 'Encyclopedia',
'EQUA': 'Equation',
'FIGURE': 'Figure',
'GEN': 'Generic',
'GOVDOC': 'Government Document',
'GRANT': 'Grant',
'HEAR': 'Hearing',
'ICOMM': 'Internet Communication',
'INPR': 'In Press',
'JFULL': 'Journal (full)',
'LEGAL': 'Legal Rule or Regulation',
'MANSCPT': 'Manuscript',
'MAP': 'Map',
'MGZN': 'Magazine article',
'MPCT': 'Motion picture',
'MULTI': 'Online Multimedia',
'MUSIC': 'Music score',
'PAMP': 'Pamphlet',
'PAT': 'Patent',
'PCOMM': 'Personal communication',
'SER': 'Serial publication',
'SLIDE': 'Slide',
'SOUND': 'Sound recording',
'STAND': 'Standard',
'STAT': 'Statute',
'UNBILL': 'Unenacted Bill',
'UNPB': 'Unpublished work',
'VIDEO': 'Video recording'
}


