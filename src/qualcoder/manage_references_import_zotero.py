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

# Imports references from a local Zotero install (7 or newer) through its local HTTP API
# (read-only, no authentication). One dialog lists libraries and collections on the left and
# their references on the right; attachments are looked up only for the chosen references.

import datetime
import http.client
import json
import logging
import os
import re
import threading
from urllib.parse import urlparse
from urllib.request import url2pathname

from PyQt6 import QtWidgets, QtCore, QtGui
import qtawesome as qta

from rispy import TAG_KEY_MAPPING

from .GUI.ui_dialog_zotero_import import Ui_DialogZoteroImport
from .helpers import Message
from .manage_references_import import ATTACHMENT_EXTENSIONS, DUPLICATE_COLOR, import_progress_dialog, \
    reference_signature

logger = logging.getLogger(__name__)

# Zotero listens on 127.0.0.1; "localhost" can resolve to IPv6 first and delay every request.
ZOTERO_HOST = "127.0.0.1"
ZOTERO_PORT = 23119
CONNECT_TIMEOUT = 2
READ_TIMEOUT = 60
USER_LIBRARY = "users/0"

# Attachment content types QualCoder can import, and their file extension.
ATTACHMENT_CONTENT_TYPES = {"application/pdf": ".pdf", "application/epub+zip": ".epub"}

# Zotero itemType -> RIS TY code
TYPE_MAP = {
    "journalArticle": "JOUR", "book": "BOOK", "bookSection": "CHAP",
    "conferencePaper": "CONF", "thesis": "THES", "report": "RPRT",
    "magazineArticle": "MGZN", "newspaperArticle": "NEWS", "webpage": "ELEC",
    "blogPost": "ELEC", "manuscript": "UNPB", "patent": "PAT", "preprint": "JOUR",
    "encyclopediaArticle": "CHAP", "dictionaryEntry": "CHAP",
    "presentation": "GEN", "document": "GEN",
}

# Item types listed at the top level that are not references.
NOT_REFERENCE_TYPES = ("note", "annotation")


class ZoteroApiError(Exception):
    """ Zotero answered, but not with the expected data. """


class ZoteroLocalApi:
    """ Read-only client for the Zotero local API. Holds no state, so it is thread safe. """

    def get(self, path):
        """ One GET to Zotero on this computer.
        Args:
            path: String, starting with /api/
        Returns:
            (status Integer, headers, body String)
        Raises:
            OSError when nothing answers on the Zotero port
        """

        conn = http.client.HTTPConnection(ZOTERO_HOST, ZOTERO_PORT, timeout=CONNECT_TIMEOUT)
        try:
            conn.connect()
            conn.sock.settimeout(READ_TIMEOUT)
            conn.request("GET", path, headers={"Zotero-API-Version": "3", "Accept": "application/json",
                                               "Zotero-Allowed-Request": "1"})
            response = conn.getresponse()
            body = response.read().decode("utf-8", errors="replace")
            return response.status, response.headers, body
        finally:
            conn.close()

    def connection_status(self):
        """ Whether Zotero is open and lets other applications read its library.
        Returns:
            "ready", "not_running", "disabled" or "too_old"
        """

        try:
            status, _headers, body = self.get("/api/")
        except (OSError, http.client.HTTPException):
            return "not_running"
        if status == 200:
            return "ready"
        if status == 403 or "not enabled" in body.lower():
            return "disabled"
        return "too_old"

    def get_list(self, path):
        """ Every result of a list request, in one reply: Zotero re-runs the search for each page,
        so no page size is asked for. Asks again only if the reply is shorter than Total-Results.
        """

        results = []
        while True:
            page_path = path
            if results:
                page_path += ("&" if "?" in path else "?") + f"start={len(results)}"
            status, headers, body = self.get(page_path)
            if status != 200:
                raise ZoteroApiError(body.strip() or f"Zotero answered {status}")
            page = json.loads(body)
            if not isinstance(page, list):
                raise ZoteroApiError("Zotero did not send a list")
            results.extend(page)
            try:
                total = int(headers.get("Total-Results", len(results)))
            except ValueError:
                total = len(results)
            if not page or len(results) >= total:
                return results

    def list_libraries(self):
        """ The user library and the group libraries.
        Returns:
            List of dicts with keys path ("users/0" or "groups/<id>") and name (None for the
            user library).
        """

        libraries = [{"path": USER_LIBRARY, "name": None}]
        try:
            groups = self.get_list(f"/api/{USER_LIBRARY}/groups")
        except (ZoteroApiError, ValueError) as err:
            logger.warning(f"Zotero groups not listed: {err}")
            groups = []
        for group in groups:
            group_id = group.get("id")
            if group_id is None:
                continue
            name = (group.get("data") or {}).get("name") or str(group_id)
            libraries.append({"path": f"groups/{group_id}", "name": name})
        return libraries

    def list_collections(self, library_path):
        """ Collections of a library.
        Returns:
            List of dicts with keys key, name and parent (parent collection key or None).
        """

        collections = []
        for collection in self.get_list(f"/api/{library_path}/collections"):
            data = collection.get("data") or {}
            key = collection.get("key") or data.get("key")
            if not key:
                continue
            collections.append({"key": key, "name": data.get("name") or "",
                                "parent": data.get("parentCollection") or None})
        return collections

    def list_item_type_names(self):
        """ Zotero's names for its item types, in Zotero's language. Empty dict on failure. """

        try:
            status, _headers, body = self.get("/api/itemTypes")
            if status != 200:
                return {}
            return {t.get("itemType"): t.get("localized") for t in json.loads(body)}
        except (OSError, http.client.HTTPException, ValueError, AttributeError) as err:
            logger.debug(f"Zotero item type names not read: {err}")
            return {}

    def list_top_items(self, library_path, collection_key=None):
        """ Top-level references of a library, or of one collection. """

        if collection_key:
            path = f"/api/{library_path}/collections/{collection_key}/items/top"
        else:
            path = f"/api/{library_path}/items/top"
        return [item for item in self.get_list(path)
                if (item.get("data") or {}).get("itemType") not in NOT_REFERENCE_TYPES]

    def list_file_attachments(self, library_path, item):
        """ PDF and EPUB attachments of a reference, as Zotero item dicts. A standalone
        attachment is its own file. Asks Zotero only when the reference has children.
        """

        data = item.get("data") or {}
        if data.get("itemType") == "attachment":
            children = [item]
        elif (item.get("meta") or {}).get("numChildren", 1):
            children = self.get_list(f"/api/{library_path}/items/{item.get('key')}/children")
        else:
            children = []
        return [child for child in children if attachment_extension(child.get("data") or {})]

    def attachment_file_path(self, library_path, attachment):
        """ Path of an attachment file on this computer, or None. Zotero reports where the file
        is, so it is read in place instead of being downloaded.
        """

        data = attachment.get("data") or {}
        path = file_url_to_path(((attachment.get("links") or {}).get("enclosure") or {}).get("href"))
        if path and os.path.isfile(path):
            return path
        key = attachment.get("key") or data.get("key")
        if key:
            try:
                status, _headers, body = self.get(f"/api/{library_path}/items/{key}/file/view/url")
                path = file_url_to_path(body.strip()) if status == 200 else None
                if path and os.path.isfile(path):
                    return path
            except (OSError, http.client.HTTPException) as err:
                logger.warning(f"Zotero attachment location not read: {key} : {err}")
        # Linked file outside the Zotero storage folder
        if data.get("linkMode") == "linked_file" and data.get("path") and os.path.isfile(data["path"]):
            return data["path"]
        # Last resort: default Zotero storage folder
        if key and data.get("filename"):
            guess = os.path.join(os.path.expanduser("~"), "Zotero", "storage", key, data["filename"])
            if os.path.isfile(guess):
                return guess
        return None


def file_url_to_path(url):
    """ A file:// URL as a local path, or None. """

    if not url or not str(url).lower().startswith("file:"):
        return None
    parsed = urlparse(str(url).strip())
    path = url2pathname(parsed.path)
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{path}"  # Network share
    return path


def attachment_extension(data):
    """ ".pdf" or ".epub" for an attachment QualCoder can import, else "". """

    if data.get("itemType") != "attachment" or data.get("linkMode") == "linked_url":
        return ""
    extension = ATTACHMENT_CONTENT_TYPES.get((data.get("contentType") or "").lower(), "")
    if extension:
        return extension
    name = (data.get("filename") or data.get("path") or data.get("title") or "").lower()
    for extension in ATTACHMENT_EXTENSIONS:
        if name.endswith(extension):
            return extension
    return ""


# --- Zotero item to RIS ---

def item_title(data):
    """ Title of a Zotero item; legal cases, statutes and emails name it differently. """

    for field in ("title", "caseName", "nameOfAct", "subject", "filename"):
        value = str(data.get(field) or "").strip()
        if value:
            return value
    return ""


def item_year(item):
    """ Four digit year of a Zotero item, or "". """

    parsed = (item.get("meta") or {}).get("parsedDate") or ""
    match = re.search(r"\d{4}", parsed or (item.get("data") or {}).get("date") or "")
    return match.group(0) if match else ""


def creators_to_ris_tags(creators):
    """ Splits creators into authors (AU) and editors (A2), each joined with "; ". """

    authors = []
    editors = []
    for c in creators or []:
        if c.get("lastName") or c.get("firstName"):
            name = c.get("lastName") or ""  # the key may exist holding None
            if c.get("firstName"):
                name = f"{name}, {c.get('firstName') or ''}".strip(", ")
        else:
            name = c.get("name") or ""
        if not name:
            continue
        if c.get("creatorType") == "editor":
            editors.append(name)
        else:
            authors.append(name)
    tags = []
    if authors:
        tags.append(("AU", "; ".join(authors)))
    if editors:
        tags.append(("A2", "; ".join(editors)))
    return tags


def item_to_ris_tags(data):
    """ Converts a Zotero item data dict into RIS (tag, value) pairs. """

    tags = [("TY", TYPE_MAP.get(data.get("itemType", ""), "GEN"))]
    title = item_title(data)
    if title:
        tags.append(("TI", title))
    tags.extend(creators_to_ris_tags(data.get("creators")))
    # Year (4 digits) and full date.
    date_ = data.get("date", "")
    if date_:
        m = re.search(r"\d{4}", date_)
        if m:
            tags.append(("PY", m.group(0)))
        tags.append(("DA", date_))
    # Journal or secondary title (book, proceedings)
    if data.get("publicationTitle"):
        tags.append(("JO", data["publicationTitle"]))
    for k in ("bookTitle", "proceedingsTitle", "encyclopediaTitle", "dictionaryTitle"):
        if data.get(k):
            tags.append(("T2", data[k]))
            break
    if data.get("series"):
        tags.append(("T3", data["series"]))
    if data.get("volume"):
        tags.append(("VL", data["volume"]))
    if data.get("issue"):
        tags.append(("IS", data["issue"]))
    # Pages: split start and end
    pages = data.get("pages", "")
    if pages:
        pages_norm = pages.replace("\u2013", "-").replace("\u2014", "-")
        pp = re.split(r"\s*-\s*", pages_norm, maxsplit=1)
        tags.append(("SP", pp[0].strip()))
        if len(pp) > 1 and pp[1].strip():
            tags.append(("EP", pp[1].strip()))
    if data.get("publisher"):
        tags.append(("PB", data["publisher"]))
    if data.get("place"):
        tags.append(("CY", data["place"]))
    if data.get("ISBN"):
        tags.append(("SN", data["ISBN"]))
    elif data.get("ISSN"):
        tags.append(("SN", data["ISSN"]))
    if data.get("DOI"):
        tags.append(("DO", data["DOI"]))
    if data.get("url"):
        tags.append(("UR", data["url"]))
    if data.get("abstractNote"):
        tags.append(("AB", data["abstractNote"]))
    if data.get("language"):
        tags.append(("LA", data["language"]))
    if data.get("edition"):
        tags.append(("ET", data["edition"]))
    kw = [t.get("tag", "") for t in data.get("tags", []) if t.get("tag")]
    if kw:
        tags.append(("KW", "; ".join(kw)))
    return tags


# --- Dialog ---

class _BackgroundResult(QtCore.QObject):
    """ Carries the result of a background request back to the GUI thread. """

    finished = QtCore.pyqtSignal(str, object, object, str)  # kind, node key, result, error


class DialogZoteroImport(QtWidgets.QDialog):
    """ Browse the Zotero libraries and collections and check the references to import.
    Requests to Zotero run in daemon threads, so the dialog stays responsive and nothing is left
    running when QualCoder closes. Checked references are kept while browsing.
    """

    COL_CHECK = 0
    COL_TITLE = 1
    COL_CREATOR = 2
    COL_YEAR = 3
    COL_TYPE = 4
    COL_ATTACHMENT = 5
    COL_STATUS = 6

    NODE_ROLE = QtCore.Qt.ItemDataRole.UserRole  # (library path, collection key or None)
    ROW_ROLE = QtCore.Qt.ItemDataRole.UserRole  # Index into shown_items
    SEARCH_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1  # Lowercase text the filter looks in

    def __init__(self, app, parent, api, existing_signatures):
        """
        Args:
            app: App class
            parent: parent widget
            api: ZoteroLocalApi
            existing_signatures: Set of signatures of the references already in the project
        """

        super().__init__(parent)
        self.app = app
        self.api = api
        self.existing_signatures = existing_signatures
        self.item_type_names = {}
        self.items_by_node = {}  # (library path, collection key) -> list of Zotero items
        self.chosen = {}  # (library path, item key) -> Zotero item, in the order checked
        self.shown_node = None
        self.shown_items = []
        self.shown_duplicates = []
        self.closed = False
        self.background_result = _BackgroundResult()
        self.background_result.finished.connect(self._on_background_finished)

        self.ui = Ui_DialogZoteroImport()
        self.ui.setupUi(self)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowType.WindowContextHelpButtonHint)
        self.setStyleSheet(f'font: {self.app.settings["fontsize"]}pt "{self.app.settings["font"]}";')
        table = self.ui.tableWidget_items
        table.setHorizontalHeaderLabels([_("Import"), _("Title"), _("Creator"), _("Year"), _("Type"),
                                         _("Attachment"), _("Status")])
        table.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        header = table.horizontalHeader()
        resize = QtWidgets.QHeaderView.ResizeMode
        for column in (self.COL_CHECK, self.COL_YEAR, self.COL_ATTACHMENT, self.COL_STATUS):
            header.setSectionResizeMode(column, resize.ResizeToContents)
        header.setSectionResizeMode(self.COL_TITLE, resize.Stretch)
        header.setSectionResizeMode(self.COL_CREATOR, resize.Interactive)
        header.setSectionResizeMode(self.COL_TYPE, resize.Interactive)
        table.setColumnWidth(self.COL_CREATOR, 140)
        table.setColumnWidth(self.COL_TYPE, 130)
        self.ui.splitter.setSizes([230, 870])
        self.import_button = self.ui.buttonBox.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)

        self.ui.pushButton_retry.clicked.connect(self.connect_to_zotero)
        self.ui.treeWidget_collections.currentItemChanged.connect(self._on_node_selected)
        self.ui.lineEdit_filter.textChanged.connect(self._apply_filter)
        self.ui.pushButton_select_all.clicked.connect(lambda: self._check_shown_rows("all"))
        self.ui.pushButton_select_none.clicked.connect(lambda: self._check_shown_rows("none"))
        self.ui.pushButton_select_new.clicked.connect(lambda: self._check_shown_rows("new"))
        table.itemChanged.connect(self._on_table_item_changed)
        # Hidden rows do not follow a sort: filter again once the table is sorted
        header.sortIndicatorChanged.connect(lambda: QtCore.QTimer.singleShot(0, self._apply_filter))
        table.cellDoubleClicked.connect(self._toggle_row)
        self._update_summary()
        self.connect_to_zotero()

    # --- Background requests ---

    def _run_in_background(self, kind, node, request):
        """ Runs request() in a daemon thread; the result comes back through a queued signal. """

        result_signal = self.background_result.finished

        def worker():
            try:
                result, error = request(), ""
            except Exception as err:
                logger.warning(f"Zotero request failed ({kind}): {err}")
                result, error = None, str(err) or err.__class__.__name__
            try:
                result_signal.emit(kind, node, result, error)
            except RuntimeError:
                pass  # Dialog already deleted

        threading.Thread(target=worker, daemon=True, name="zotero-import").start()

    def _on_background_finished(self, kind, node, result, error):
        if self.closed:
            return
        if kind == "connect":
            self._on_connected(result, error)
        elif kind == "items":
            self._on_items_loaded(node, result, error)

    def done(self, result):
        self.closed = True
        super().done(result)

    # --- Connection ---

    def connect_to_zotero(self):
        """ Checks that Zotero answers, then loads the libraries and their collections. """

        self._show_message(_("Connecting to Zotero..."), can_retry=False)
        api = self.api

        def request():
            status = api.connection_status()
            if status != "ready":
                return {"status": status}
            libraries = api.list_libraries()
            for library in libraries:
                try:
                    library["collections"] = api.list_collections(library["path"])
                except (ZoteroApiError, ValueError) as err:
                    logger.warning(f"Zotero collections not listed: {library['path']} : {err}")
                    library["collections"] = []
            return {"status": status, "libraries": libraries,
                    "item_type_names": api.list_item_type_names()}

        self._run_in_background("connect", None, request)

    def _on_connected(self, result, error):
        if error or not result:
            self._show_message(_("Could not connect to the local Zotero API.") + "\n\n" + error, can_retry=True)
            return
        if result["status"] != "ready":
            msg = _("Could not connect to the local Zotero API.") + "\n\n" + _("Requirements:") + "\n"
            if result["status"] == "disabled":
                msg += _("- Enable the local API in Zotero: Settings, Advanced, General, and check "
                         "'Allow other applications on this computer to communicate with Zotero'.") + "\n"
                msg += _("- If you cannot find that option: Settings, Advanced, Config Editor, set "
                         "extensions.zotero.httpServer.enabled to true.") + "\n"
                msg += _("Then restart Zotero.")
            else:
                msg += _("- Zotero open and running (version 7 or newer).")
            self._show_message(msg, can_retry=True)
            return
        self.item_type_names = result["item_type_names"]
        self._fill_tree(result["libraries"])
        self.ui.stackedWidget.setCurrentWidget(self.ui.page_browser)
        self.ui.lineEdit_filter.setFocus()

    def _show_message(self, text, can_retry):
        self.ui.label_message.setText(text)
        self.ui.pushButton_retry.setVisible(can_retry)
        self.ui.stackedWidget.setCurrentWidget(self.ui.page_message)

    # --- Libraries and collections ---

    def _fill_tree(self, libraries):
        """ One top-level node per library, with its collections nested under it. """

        tree = self.ui.treeWidget_collections
        tree.blockSignals(True)
        tree.clear()
        library_icon = qta.icon('mdi6.book-open-variant')
        collection_icon = qta.icon('mdi6.folder-outline')
        first_node = None
        for library in libraries:
            library_node = QtWidgets.QTreeWidgetItem([library["name"] or _("My Library")])
            library_node.setData(0, self.NODE_ROLE, (library["path"], None))
            library_node.setIcon(0, library_icon)
            font = library_node.font(0)
            font.setBold(True)
            library_node.setFont(0, font)
            tree.addTopLevelItem(library_node)
            if first_node is None:
                first_node = library_node
            # Parents before children; a collection whose parent is missing hangs from the library
            collections = sorted(library.get("collections", []), key=lambda c: c["name"].lower())
            known_keys = {c["key"] for c in collections}
            nodes = {}
            pending = collections
            while pending:
                waiting = []
                for collection in pending:
                    parent = collection["parent"] if collection["parent"] in known_keys else None
                    if parent is not None and parent not in nodes:
                        waiting.append(collection)
                        continue
                    node = QtWidgets.QTreeWidgetItem([collection["name"]])
                    node.setData(0, self.NODE_ROLE, (library["path"], collection["key"]))
                    node.setIcon(0, collection_icon)
                    node.setToolTip(0, collection["name"])
                    (nodes[parent] if parent is not None else library_node).addChild(node)
                    nodes[collection["key"]] = node
                if len(waiting) == len(pending):  # Parents point at each other
                    known_keys -= {c["parent"] for c in waiting}
                pending = waiting
            library_node.setExpanded(True)
        tree.blockSignals(False)
        if first_node is not None:
            tree.setCurrentItem(first_node)

    def _on_node_selected(self, current, _previous=None):
        """ Shows the references of the chosen library or collection, loading them once. """

        if current is None:
            return
        node = current.data(0, self.NODE_ROLE)
        self.shown_node = node
        if node in self.items_by_node:
            self._fill_table(self.items_by_node[node])
            return
        self._clear_table()
        self.ui.label_list_status.setText(_("Loading..."))
        api = self.api
        self._run_in_background("items", node, lambda: api.list_top_items(node[0], node[1]))

    def _on_items_loaded(self, node, items, error):
        if not error:
            self.items_by_node[node] = items
        if node != self.shown_node:
            return
        if error:
            self.ui.label_list_status.setText(_("Could not connect to the local Zotero API.") + " " + error)
            return
        self._fill_table(items)

    # --- References table ---

    def _clear_table(self):
        table = self.ui.tableWidget_items
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(0)
        table.blockSignals(False)
        self.shown_items = []
        self.shown_duplicates = []

    def _read_only_cell(self, text):
        cell = QtWidgets.QTableWidgetItem(str(text))
        cell.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable)
        return cell

    def _attachment_label(self, item):
        """ "PDF" or "EPUB" for the file Zotero considers the main one, else "". """

        data = item.get("data") or {}
        if data.get("itemType") == "attachment":
            return attachment_extension(data)[1:].upper()
        content_type = ((item.get("links") or {}).get("attachment") or {}).get("attachmentType") or ""
        return ATTACHMENT_CONTENT_TYPES.get(content_type.lower(), "")[1:].upper()

    def _fill_table(self, items):
        """ One row per reference of the shown node. References already in the project, or
        repeated in this list, are marked as duplicates.
        """

        self._clear_table()
        table = self.ui.tableWidget_items
        library_path = self.shown_node[0]
        self.shown_items = items
        duplicate_brush = QtGui.QBrush(QtGui.QColor(DUPLICATE_COLOR))
        seen_signatures = set()
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        table.setRowCount(len(items))
        for row, item in enumerate(items):
            data = item.get("data") or {}
            signature = reference_signature(item_to_ris_tags(data))
            duplicate = bool(signature) and (signature in self.existing_signatures
                                             or signature in seen_signatures)
            if signature:
                seen_signatures.add(signature)
            self.shown_duplicates.append(duplicate)
            title = item_title(data) or _("(untitled)")
            creator = (item.get("meta") or {}).get("creatorSummary") or ""
            year = item_year(item)
            item_type = data.get("itemType") or ""

            check = QtWidgets.QTableWidgetItem()
            check.setFlags(QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsEnabled |
                           QtCore.Qt.ItemFlag.ItemIsSelectable)
            checked = (library_path, item.get("key")) in self.chosen
            check.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
            check.setData(self.ROW_ROLE, row)
            check.setData(self.SEARCH_ROLE, f"{title} {creator} {year}".lower())
            table.setItem(row, self.COL_CHECK, check)
            title_cell = self._read_only_cell(title)
            title_cell.setToolTip(title)
            table.setItem(row, self.COL_TITLE, title_cell)
            table.setItem(row, self.COL_CREATOR, self._read_only_cell(creator))
            table.setItem(row, self.COL_YEAR, self._read_only_cell(year))
            table.setItem(row, self.COL_TYPE, self._read_only_cell(self.item_type_names.get(item_type) or item_type))
            table.setItem(row, self.COL_ATTACHMENT, self._read_only_cell(self._attachment_label(item)))
            status_cell = self._read_only_cell(_("Duplicate") if duplicate else _("New"))
            if duplicate:
                status_cell.setForeground(duplicate_brush)
            table.setItem(row, self.COL_STATUS, status_cell)
        table.setUpdatesEnabled(True)
        table.blockSignals(False)
        table.horizontalHeader().setSortIndicator(-1, QtCore.Qt.SortOrder.AscendingOrder)
        table.setSortingEnabled(True)
        self._apply_filter()

    def _apply_filter(self, _text=None):
        """ Hides the rows whose title, creator and year do not contain the filter text. """

        table = self.ui.tableWidget_items
        query = self.ui.lineEdit_filter.text().strip().lower()
        shown = 0
        for row in range(table.rowCount()):
            hidden = bool(query) and query not in (table.item(row, self.COL_CHECK).data(self.SEARCH_ROLE) or "")
            table.setRowHidden(row, hidden)
            if not hidden:
                shown += 1
        if table.rowCount() == 0:
            self.ui.label_list_status.setText(_("No references were found."))
        else:
            self.ui.label_list_status.setText(_("References: ") + f"{shown} / {table.rowCount()}")

    def _check_shown_rows(self, mode):
        """ Checks the rows that pass the filter: "all", "none", or "new" (not duplicates). """

        table = self.ui.tableWidget_items
        library_path = self.shown_node[0] if self.shown_node else None
        table.blockSignals(True)
        for row in range(table.rowCount()):
            if table.isRowHidden(row):
                continue
            check = table.item(row, self.COL_CHECK)
            index = check.data(self.ROW_ROLE)
            checked = mode == "all" or (mode == "new" and not self.shown_duplicates[index])
            check.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
            self._set_chosen(library_path, self.shown_items[index], checked)
        table.blockSignals(False)
        self._update_summary()

    def _toggle_row(self, row, column):
        """ Double-click on a row toggles its checkbox. """

        if column == self.COL_CHECK:
            return  # The click already toggled the checkbox
        check = self.ui.tableWidget_items.item(row, self.COL_CHECK)
        if check is None:
            return
        checked = check.checkState() == QtCore.Qt.CheckState.Checked
        check.setCheckState(QtCore.Qt.CheckState.Unchecked if checked else QtCore.Qt.CheckState.Checked)

    def _on_table_item_changed(self, cell):
        if cell.column() != self.COL_CHECK or self.shown_node is None:
            return
        item = self.shown_items[cell.data(self.ROW_ROLE)]
        self._set_chosen(self.shown_node[0], item, cell.checkState() == QtCore.Qt.CheckState.Checked)
        self._update_summary()

    def _set_chosen(self, library_path, item, checked):
        key = (library_path, item.get("key"))
        if checked:
            self.chosen.setdefault(key, item)
        else:
            self.chosen.pop(key, None)

    def _update_summary(self):
        count = len(self.chosen)
        self.ui.label_summary.setText(_("Selected: ") + str(count))
        self.import_button.setText(_("Import") + (f" ({count})" if count else ""))
        self.import_button.setEnabled(count > 0)

    # --- Results ---

    def chosen_references(self):
        """ The checked references, from every library and collection visited.
        Returns:
            List of (library path, Zotero item)
        """

        return [(key[0], item) for key, item in self.chosen.items()]

    def import_attachments(self):
        """ True if attachments are to be imported. """

        return self.ui.checkBox_import_attachments.isChecked()


# --- Import ---

class ZoteroImport:
    """ Imports references, and optionally their PDF and EPUB attachments, from the local Zotero. """

    def __init__(self, app, parent_text_edit, refs_dialog):
        """
        Args:
            app: App class
            parent_text_edit: main window log
            refs_dialog: the DialogReferenceManager instance, reused to import and link files
        """

        self.app = app
        self.parent_text_edit = parent_text_edit
        self.refs_dialog = refs_dialog
        self.api = ZoteroLocalApi()

    def _emit_project_table_changes(self, tables):
        """Notify other open dialogs about changed project tables."""

        if getattr(self.app, "project_events", None) is not None:
            self.app.project_events.emit_table_changes(tables, source=self)

    def run(self):
        """ Opens the Zotero dialog, then inserts the chosen references and links their files. """

        dialog = DialogZoteroImport(self.app, self.refs_dialog, self.api,
                                    self.refs_dialog._existing_reference_signatures())
        accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        chosen = dialog.chosen_references()
        want_attachments = dialog.import_attachments()
        dialog.deleteLater()  # One per import, not kept.
        if not accepted or not chosen:
            return

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            imported = self._insert_references(chosen)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.refs_dialog.get_data()

        linked = 0
        not_retrieved = 0
        if want_attachments:
            linked, not_retrieved = self._import_attachments(imported)
            self.refs_dialog.get_data()

        msg = _("References imported: ") + f"{len(imported)}"
        if want_attachments:
            msg += "\n" + _("Attachments linked: ") + f"{linked}"
            if not_retrieved:
                msg += "\n" + _("Attachments not retrieved: ") + f"{not_retrieved}"
        self.parent_text_edit.append(_("Zotero import") + "\n" + msg + "\n========")
        Message(self.app, _("Zotero import"), msg, "Information").exec()

    def _ensure_ref_attributes(self):
        """
        Creates the Ref_* attribute types if missing (as ris.RisImport.create_file_attributes).
        """
        now_date = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = self.app.conn.cursor()
        ref_vars = {'Ref_Authors': 'character', 'Ref_Title': 'character', 'Ref_Type': 'character',
                    'Ref_Year': 'numeric', 'Ref_Journal': 'character'}
        for key in ref_vars:
            cur.execute("select name from attribute_type where name=?", [key])
            if not cur.fetchone():
                cur.execute("insert into attribute_type (name,date,owner,memo,caseOrFile,valuetype) "
                            "values(?,?,?,?,?,?)",
                            (key, now_date, self.app.settings['codername'], "", 'file', ref_vars[key]))
        self.app.conn.commit()
        self.app.delete_backup = False
        self._emit_project_table_changes(['attribute_type'])

    def _insert_references(self, chosen):
        """ Inserts the ris rows of the chosen references, with one commit and one event.
        Args:
            chosen: List of (library path, Zotero item)
        Returns:
            List of (risid, library path, Zotero item)
        """

        self._ensure_ref_attributes()
        cur = self.app.conn.cursor()
        cur.execute("select coalesce(max(risid), 0) from ris")
        risid = cur.fetchone()[0]
        imported = []
        for library_path, item in chosen:
            risid += 1
            for tag, value in item_to_ris_tags(item.get("data") or {}):
                if value is None or str(value) == "":
                    continue
                longtag = TAG_KEY_MAPPING.get(tag, tag.lower())
                cur.execute("insert into ris (risid, tag, longtag, value) values (?,?,?,?)",
                            [risid, tag, longtag, str(value)])
            imported.append((risid, library_path, item))
        self.app.conn.commit()
        self._emit_project_table_changes(['ris'])
        return imported

    def _import_attachments(self, imported):
        """ Imports and links the PDF and EPUB files of the imported references. Zotero is asked
        only about these references; repeated file names become numbered copies.
        Args:
            imported: List of (risid, library path, Zotero item)
        Returns:
            (files linked Integer, files not retrieved Integer)
        """

        with_files = [entry for entry in imported
                      if (entry[2].get("meta") or {}).get("numChildren", 1)
                      or (entry[2].get("data") or {}).get("itemType") == "attachment"]
        if not with_files:
            return 0, 0
        linked = 0
        not_retrieved = 0
        progress = import_progress_dialog(self.refs_dialog, len(with_files),
                                          item_title(with_files[0][2].get("data") or {}))
        try:
            for done, (risid, library_path, item) in enumerate(with_files, start=1):
                QtWidgets.QApplication.processEvents()
                progress.setValue(done)
                try:
                    attachments = self.api.list_file_attachments(library_path, item)
                except (OSError, http.client.HTTPException, ZoteroApiError, ValueError) as err:
                    logger.warning(f"Zotero attachments not listed: {item.get('key')} : {err}")
                    not_retrieved += 1
                    continue
                for attachment in attachments:
                    path_ = self.api.attachment_file_path(library_path, attachment)
                    if not path_:
                        not_retrieved += 1
                        continue
                    progress.setLabelText(os.path.basename(path_.replace("\\", "/")))
                    fid = self.refs_dialog._import_attachment_file(path_, progress, notify=False)
                    if fid is None:
                        not_retrieved += 1
                        continue
                    # No event and no table reload per file: once after the batch
                    self.refs_dialog.link_reference_to_files(risid, fid, notify=False, refresh=False)
                    linked += 1
        finally:
            # In a finally: a failure midway must not leave the bar stuck
            progress.close()
            progress.deleteLater()
        if linked > 0 and getattr(self.app, "project_events", None) is not None:
            # One event for the whole attachment batch, not one per file
            self.app.project_events.emit_table_changes(['source', 'attribute'], source=None)
        return linked, not_retrieved
