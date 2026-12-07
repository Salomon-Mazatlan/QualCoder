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

import csv
import importlib.util
import logging
import threading
import warnings

import networkx as nx
import qtawesome as qta
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from PyQt6 import QtCore, QtGui, QtWidgets

from .GUI.ui_dialog_text_stats import Ui_DialogTextStats
from .embedding_models import DialogEmbeddingModels
from .helpers import ExportDirectoryPathDialog, Message, select_file_to_save
from .information import DialogInformation, lexicometry_information
from .irastats import (
    available_variables,
    build_case_segments,
    build_document_segments,
    build_lexical_table,
    build_segments,
    count_overlapping_segments,
    descendant_statistics,
    export_iramuteq,
    frequency_rows,
    hapax_rows,
    specificities,
    specificity_rows,
    variable_rows,
)
from .irastats.similarity import build_graph, cooccurrence, detect_communities, draw_similarity_graph, similarity_matrix
from .irastats.ca import ca_coordinate_rows, correspondence_analysis, lexical_table_by_variable, plot_ca
from .irastats.reinert import build_uci_segments, draw_dendrogram, reinert_from_segments
from .irastats.text import lemmatization_available, lemmatizer_available, preload_lemmatizer, stemming_available
from .topic_model import (
    DEFAULT_MODEL,
    ModelNotDownloaded,
    bertopic_analysis,
    embedding_models,
    local_model_path,
    plot_topic_distribution,
    plot_topic_sizes,
    topic_by_variable,
)
from .irastats.report_html import specificites_html, statistics_html
from .irastats.report_odt import descstats_odt
from .select_items import DialogSelectItems

logger = logging.getLogger(__name__)

LANGUAGES = ["fr", "en", "de", "es", "it", "pt"]


# charts are redrawn while their view is resized; a momentarily tiny view is not worth a warning
warnings.filterwarnings("ignore", message="Tight layout not applied", category=UserWarning)

# key of each analysis tab in the names of its widgets (comboBox_<key>_export, pushButton_help_<key>)
ANALYSIS_TABS = ("stats", "sim", "ca", "reinert", "bertopic")
RUN_BUTTONS = ("pushButton_descstats_run", "pushButton_sim_run", "pushButton_ca_run", "pushButton_reinert_run",
               "pushButton_bertopic_run")


class BackgroundCancelled(Exception):
    """The user cancelled a background calculation, or another one is still running. """


class _BackgroundRelay(QtCore.QObject):
    """Carries the outcome of a background calculation back to the GUI thread. """

    done = QtCore.pyqtSignal(object, object)  # result, exception


class DialogTextStats(QtWidgets.QDialog):
    """ Text statistics in the style of the IRaMuTeQ software, computed on the
    coded segments, the case texts or the whole documents of the current project.

    Opened from the Reports menu. The analysable corpus is built with
    irastats.corpus from the project database (self.app.conn); every computation
    engine lives in the pure-Python irastats package and is unit-tested without
    a GUI. The UI is defined in src/GUI_UIs/ui_dialog_text_stats.ui (compiled to
    qualcoder/GUI/ui_dialog_text_stats.py with pyuic6, as the other dialogs); only the
    dynamic parts (icons, combo contents, export lists, signal connections) are set in code.

    Each result is stored with the settings it was computed with; exports, charts
    and pop-out windows recompute it when the settings have changed since.
    """

    def __init__(self, app, parent_textedit):
        QtWidgets.QDialog.__init__(self)
        self.app = app
        self.parent_textEdit = parent_textedit

        self.file_ids = []
        self.case_ids = []
        self.code_ids = []
        self.coder_names = []
        self.segments = []
        self.lexical_table = None
        self.descstats = None
        self.specificites_results = None
        self.statistics_variable = None
        self.statistics_p_threshold = 0.05
        self.statistics_method = "hypergeometric"
        self.ca_result = None
        self.ca_figure = None
        self.reinert_result = None
        self.bertopic_result = None
        self.bertopic_distribution = None
        self.bertopic_distribution_variable = None
        self._bertopic_segment_variables = []
        self.similarity_graph = None
        self.similarity_figure = None
        self.similarity_communities = []
        self.similarity_halo = None
        self._background_running = False
        # settings each stored result was computed with, keyed by result name
        self._result_settings = {}

        self.ui = Ui_DialogTextStats()
        self.ui.setupUi(self)
        # expose the widgets of the .ui as attributes (self.pushButton_...) so the
        # rest of this class keeps working unchanged
        for name, widget in vars(self.ui).items():
            if isinstance(widget, QtWidgets.QWidget):
                setattr(self, name, widget)

        self.setWindowTitle(_("Lexicometry (text statistics)"))
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowType.WindowContextHelpButtonHint)
        font = f'font: {self.app.settings["fontsize"]}pt "{self.app.settings["font"]}";'
        self.setStyleSheet(font)

        self._setup_icons()
        self._init_combos()
        self._connect_signals()
        self._fill_export_lists()
        # parameters on the left, results on the right
        for splitter in (self.splitter_corpus_main, self.splitter_stats_main, self.splitter_sim_main,
                         self.splitter_ca_main, self.splitter_reinert_main, self.splitter_bertopic_main):
            splitter.setSizes([270, 1000])
            splitter.setStretchFactor(1, 1)
        self.splitter_reinert.setSizes([350, 550])
        self.splitter_bertopic_dist.setSizes([200, 400])
        self._show_distribution_hint()
        # embedded matplotlib canvases (replaced on each run)
        self._sim_canvas = None
        self._ca_canvas = None
        self._reinert_dendro_canvas = None
        self._reinert_ca_canvas = None
        self._topics_canvas = None
        self._topics_dist_canvas = None
        self._reinert_ca_figure = None
        self._popout_dialogs = []
        self._icon_only_buttons()
        # embedded in the Reports tab: do not force the main window minimum size
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Ignored)
        self.resize(1100, 750)
        self.app.project_events.project_data_changed.connect(self._on_project_data_changed)

    def _on_project_data_changed(self, tables, source):
        """ Coding, cases, files or attributes changed elsewhere: stored results no
        longer match the project, so exports and charts recompute them. """

        if source is self or not isinstance(tables, list):
            return
        document_tables = {"source", "attribute", "attribute_type"}
        corpus_tables = set(document_tables)
        if self.code_ids:
            corpus_tables |= {"code_name", "code_text", "cases", "case_text"}
        elif self.case_ids:
            corpus_tables |= {"cases", "case_text"}
        changed = set(tables)
        if corpus_tables.isdisjoint(changed):
            return
        self.segments = []
        bertopic_on_documents = self.comboBox_bertopic_unit.currentData() == "documents"
        for name in list(self._result_settings):
            if name == "bertopic" and bertopic_on_documents and document_tables.isdisjoint(changed):
                continue  # whole documents do not depend on coding or cases
            del self._result_settings[name]

    def _setup_icons(self):
        """qtawesome icons for the buttons. """

        icons = {
            "pushButton_select_files": "mdi6.file-outline",
            "pushButton_select_cases": "mdi6.account-multiple",
            "pushButton_select_codes": "mdi6.text",
            "pushButton_select_coders": "mdi6.account-edit-outline",
            "pushButton_clear_selection": "mdi6.reload",
            "pushButton_build_corpus": "mdi6.play",
            "pushButton_export_iramuteq": "mdi6.export",
            "pushButton_bertopic_models": "mdi6.tray-arrow-down",
            "pushButton_info": "mdi6.help",
        }
        for key in ANALYSIS_TABS:
            icons[f"pushButton_help_{key}"] = "mdi6.help"
            getattr(self, f"label_{key}_export").setPixmap(qta.icon("mdi6.export").pixmap(22, 22))
            if key != "stats":
                icons[f"pushButton_{key}_window"] = "mdi6.open-in-new"
        for name in RUN_BUTTONS:
            icons[name] = "mdi6.play"
        for name, icon in icons.items():
            getattr(self, name).setIcon(qta.icon(icon, options=[{'scale_factor': 1.4}]))

    def _init_combos(self):
        """Static combo contents; the partition variable combos are filled from the
        project database by _fill_variable_combo / _refresh_variable_combos. """

        self.comboBox_language.addItems(LANGUAGES)
        lang = self.app.settings.get("language", "en")
        self.comboBox_language.setCurrentText(lang if lang in LANGUAGES else "en")
        self.comboBox_sim_method.addItem(_("Jaccard index"), "jaccard")
        self.comboBox_sim_method.addItem("chi2", "chi2")
        self.comboBox_sim_halo.addItem("")
        self.comboBox_bertopic_unit.addItem(_("Corpus segments"), "segments")
        self.comboBox_bertopic_unit.addItem(_("Whole documents"), "documents")
        self.comboBox_bertopic_unit.addItem(_("Text segments (Reinert size)"), "uci")
        self.comboBox_bertopic_model.addItems([model["name"] for model in embedding_models()])
        self._show_model_download_status()
        self.comboBox_spec_method.addItem(_("Hypergeometric (Lafon)"), "hypergeometric")
        self.comboBox_spec_method.addItem(_("Chi-square"), "chi2")
        self.checkBox_lemmatize.setChecked(lemmatizer_available())
        self._update_normalisation_options()
        self._fill_variable_combo(self.comboBox_stats_variable)
        self._fill_variable_combo(self.comboBox_ca_variable)
        self.comboBox_ca_variable.insertItem(0, _("Segments"), "__segments__")
        self._fill_variable_combo(self.comboBox_bertopic_variable)

    def _connect_signals(self):
        """Signal connections of the .ui widgets. """

        self.pushButton_select_files.clicked.connect(self.select_files)
        self.pushButton_select_cases.clicked.connect(self.select_cases)
        self.pushButton_select_codes.clicked.connect(self.select_codes)
        self.pushButton_select_coders.clicked.connect(self.select_coders)
        self.pushButton_clear_selection.clicked.connect(self.clear_selection)
        self.comboBox_language.currentIndexChanged.connect(self._update_normalisation_options)
        self.checkBox_lemmatize.toggled.connect(self._update_normalisation_options)
        self.pushButton_build_corpus.clicked.connect(self.build_corpus)
        self.pushButton_export_iramuteq.clicked.connect(self.export_iramuteq_dialog)
        self.pushButton_descstats_run.clicked.connect(self.run_statistics)
        self.pushButton_sim_run.clicked.connect(self.run_similarity)
        self.pushButton_ca_run.clicked.connect(self.run_ca)
        self.pushButton_reinert_run.clicked.connect(self.run_reinert)
        self.pushButton_bertopic_run.clicked.connect(self.run_bertopic)
        self.pushButton_sim_window.clicked.connect(self.popout_similarity)
        self.pushButton_ca_window.clicked.connect(self.popout_ca)
        self.pushButton_reinert_window.clicked.connect(self._popout_reinert_view)
        self.pushButton_bertopic_window.clicked.connect(self._popout_bertopic_view)
        self.treeWidget_reinert.itemClicked.connect(self.reinert_class_selected)
        self.tabWidget_reinert_views.currentChanged.connect(self._show_reinert_view)
        self.tabWidget_bertopic_views.currentChanged.connect(self._show_bertopic_view)
        self.comboBox_bertopic_variable.currentIndexChanged.connect(self._bertopic_variable_changed)
        self.pushButton_bertopic_models.clicked.connect(self._open_model_manager)
        self.pushButton_info.clicked.connect(self.analysis_information)
        for key in ANALYSIS_TABS:
            getattr(self, f"pushButton_help_{key}").clicked.connect(self.analysis_information)

    def _fill_export_lists(self):
        """ Export list of each tab, next to its export icon (as in Code Retrieval):
        choosing an option exports it, then the list goes back to blank. """

        options = {
            "stats": [
                ("html", _("Statistics report (HTML)"), self.export_descstats_html),
                ("odt", _("Statistics report (ODT)"), self.export_descstats_odt),
                ("csv", _("Frequencies (CSV)"), self.export_descstats_csv),
                ("spec_csv", _("Specificities (CSV)"), self.export_specificites_csv),
                ("spec_html", _("Specificities report (HTML)"), self.export_specificites_html)],
            "sim": [
                ("png", _("Similarity graph (PNG)"), self.export_similarity_png)],
            "ca": [
                ("png", _("Factor map (PNG)"), self.export_ca_png),
                ("csv", _("Coordinates (CSV)"), self.export_ca_csv)],
            "reinert": [
                ("csv", _("Classification (CSV)"), self.export_reinert_csv),
                ("dendrogram_png", _("Dendrogram (PNG)"), self.export_reinert_dendrogram_png),
                ("map_png", _("Factor map (PNG)"), self.export_reinert_ca_png)],
            "bertopic": [
                ("csv", _("Topics (CSV)"), self.export_bertopic_csv),
                ("sizes_png", _("Topic sizes chart (PNG)"), self.export_topics_chart_png),
                ("distribution_png", _("Distribution chart (PNG)"), self.export_topics_distribution_png)],
        }
        self._export_functions = {}
        for key, entries in options.items():
            combo = getattr(self, f"comboBox_{key}_export")
            combo.addItem("", "")
            for option, text, function in entries:
                combo.addItem(text, option)
                self._export_functions[(key, option)] = function
            combo.currentIndexChanged.connect(lambda _index, tab=key: self._export_option_selected(tab))

    def _export_option_selected(self, key: str):
        combo = getattr(self, f"comboBox_{key}_export")
        option = combo.currentData()
        if not option:
            return
        combo.blockSignals(True)
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
        self._export_functions[(key, option)]()

    def _update_normalisation_options(self):
        """ Lemmatization needs a supported language (and Python's lzma module);
        light stemming only exists for French and English and gives way to
        lemmatization. The language dictionary is loaded in the background. """

        language = self.comboBox_language.currentText()
        can_lemmatize = lemmatization_available(language)
        self.checkBox_lemmatize.setEnabled(can_lemmatize)
        if not lemmatizer_available():
            self.checkBox_lemmatize.setToolTip(
                _("Lemmatization is not available: this Python installation has no lzma module."))
        can_stem = stemming_available(language) and not self._use_lemmatization()
        self.checkBox_stem.setEnabled(can_stem)
        if self._use_lemmatization():
            preload_lemmatizer(language)

    def _use_lemmatization(self) -> bool:
        return self.checkBox_lemmatize.isChecked() and self.checkBox_lemmatize.isEnabled()

    def _use_stemming(self) -> bool:
        return self.checkBox_stem.isChecked() and self.checkBox_stem.isEnabled()

    def analysis_information(self):
        ui = DialogInformation(self.app, _("Text analysis"), lexicometry_information)
        ui.exec()


    def _fit_table(self, table, max_col_width: int = 500):
        """ Resize the columns to their contents but cap them at max_col_width,
        then wrap the rows so long cell texts stay readable and fit. """

        table.setWordWrap(True)
        table.resizeColumnsToContents()
        for col in range(table.columnCount()):
            if table.columnWidth(col) > max_col_width:
                table.setColumnWidth(col, max_col_width)
        table.resizeRowsToContents()

    def _embed_figure(self, placeholder_name: str, figure, canvas_attr: str):
        """Embed a matplotlib Figure in a placeholder widget of the .ui, replacing
        any previous canvas (the figures are recomputed on each run). """

        placeholder = getattr(self, placeholder_name)
        layout = placeholder.layout()
        old = getattr(self, canvas_attr, None)
        if old is not None:
            layout.removeWidget(old)
            old.deleteLater()
        # recompute the margins at each resize so titles and labels stay inside the view
        if hasattr(figure, "set_layout_engine"):
            figure.set_layout_engine("tight")
        canvas = FigureCanvas(figure)
        layout.addWidget(canvas)
        setattr(self, canvas_attr, canvas)

    def _remove_embedded_figure(self, canvas_attr: str):
        canvas = getattr(self, canvas_attr, None)
        if canvas is not None:
            canvas.parentWidget().layout().removeWidget(canvas)
            canvas.deleteLater()
            setattr(self, canvas_attr, None)

    def _popout(self, figure, title: str):
        """Open a figure in a separate non-blocking window (kept referenced). """

        dialog = DialogFigure(self.app, figure, title)
        dialog.finished.connect(lambda _result, closed=dialog: self._forget_popout(closed))
        dialog.show()
        self._popout_dialogs.append(dialog)

    def _forget_popout(self, dialog):
        if dialog in self._popout_dialogs:
            self._popout_dialogs.remove(dialog)

    def popout_similarity(self):
        if not self._ensure_similarity_current():
            return
        self._popout(draw_similarity_graph(self.similarity_graph, halo=self.similarity_halo),
                     _("Similarity graph"))

    def popout_ca(self):
        if not self._ensure_ca_current():
            return
        self._popout(plot_ca(self.ca_result, axes=(0, 1)), _("Correspondence analysis"))

    def popout_reinert_dendrogram(self):
        if not self._ensure_reinert_current():
            return
        self._popout(draw_dendrogram(self.reinert_result), _("Reinert classification dendrogram"))

    def popout_reinert_ca(self):
        if not self._ensure_reinert_current():
            return
        self._popout(plot_ca(self.reinert_result["ca"], axes=(0, 1)),
                      _("Reinert classification: correspondence analysis (forms x classes)"))

    def popout_topics_chart(self):
        if not self._ensure_bertopic_current():
            return
        self._popout(plot_topic_sizes(self.bertopic_result), _("Topics") + ": " + _("topic sizes"))

    def _popout_reinert_view(self):
        if self.tabWidget_reinert_views.currentWidget() is self.page_reinert_map:
            self.popout_reinert_ca()
        else:
            self.popout_reinert_dendrogram()

    def _popout_bertopic_view(self):
        if self.tabWidget_bertopic_views.currentWidget() is self.page_bertopic_distribution:
            self.popout_topics_distribution()
        else:
            self.popout_topics_chart()

    def popout_topics_distribution(self):
        if not self._ensure_bertopic_current():
            return
        if not self._ensure_bertopic_distribution_current():
            return
        modalities, topic_ids, counts = self.bertopic_distribution
        self._popout(plot_topic_distribution(modalities, topic_ids, counts),
                      _("Topics") + ": " + _("topic distribution"))

    def _icon_only_buttons(self):
        """Icon-only buttons (as in Reports > Code Retrieval): the text label of
        each button moves to its tooltip, so the rows stay compact with larger
        fonts. """

        for button in self.findChildren(QtWidgets.QPushButton):
            label = button.text()
            if not label:
                continue
            tooltip = button.toolTip()
            if tooltip and label.lower() not in tooltip.lower():
                tooltip = f"{label} - {tooltip}"
            elif not tooltip:
                tooltip = label
            button.setToolTip(tooltip)
            button.setText("")

    # --- Selection (same helpers as the other Reports dialogs) ---

    def select_files(self):
        """ Restrict the corpus to the selected text files. """

        filenames = self.app.get_text_filenames()
        if not filenames:
            return
        selection_list = [{"id": -1, "name": ""}] + filenames
        ui = DialogSelectItems(self.app, selection_list, _("Select files"), "many",
                               preselected=self.file_ids)
        if not ui.exec():
            return
        selected = ui.get_selected()
        if not selected or any(row["id"] == -1 for row in selected):
            self.file_ids = []
        else:
            self.file_ids = [row["id"] for row in selected]
        self._update_selection_label()

    def select_cases(self):
        """ Restrict the corpus to the segments of the selected cases. """

        cases = self.app.get_casenames()
        if not cases:
            Message(self.app, _("No cases"), _("No cases")).exec()
            return
        selection_list = [{"id": -1, "name": ""}] + cases
        ui = DialogSelectItems(self.app, selection_list, _("Select cases"), "many",
                               preselected=self.case_ids)
        if not ui.exec():
            return
        selected = ui.get_selected()
        if not selected or any(row["id"] == -1 for row in selected):
            self.case_ids = []
        else:
            self.case_ids = [row["id"] for row in selected]
        self._update_selection_label()

    def select_codes(self):
        """ Restrict the corpus to the selected codes. """

        cur = self.app.conn.cursor()
        cur.execute("select cid, name from code_name order by lower(name)")
        codes = [{"id": row[0], "name": row[1]} for row in cur.fetchall()]
        if not codes:
            return
        selection_list = [{"id": -1, "name": ""}] + codes
        ui = DialogSelectItems(self.app, selection_list, _("Select codes"), "many",
                               preselected=self.code_ids)
        if not ui.exec():
            return
        selected = ui.get_selected()
        if not selected or any(row["id"] == -1 for row in selected):
            self.code_ids = []
        else:
            self.code_ids = [row["id"] for row in selected]
        self._update_selection_label()

    def select_coders(self):
        """ Restrict the coded texts to the selected coders. """

        cur = self.app.conn.cursor()
        cur.execute("select distinct owner from code_text where owner is not null order by lower(owner)")
        coders = [{"id": row[0], "name": row[0]} for row in cur.fetchall()]
        if not coders:
            return
        selection_list = [{"id": -1, "name": ""}] + coders
        ui = DialogSelectItems(self.app, selection_list, _("Select coders"), "many",
                               preselected=self.coder_names)
        if not ui.exec():
            return
        selected = ui.get_selected()
        if not selected or any(row["id"] == -1 for row in selected):
            self.coder_names = []
        else:
            self.coder_names = [row["name"] for row in selected]
        self._update_selection_label()
        if self.coder_names and not self.code_ids:
            Message(self.app, _("Select coders"),
                    _("The coder selection applies only when specific codes are selected.")).exec()

    def clear_selection(self):
        """ Back to the whole project: no file, case, code or coder filter.
        The corpus preview is emptied until the corpus is built again. """

        self.file_ids = []
        self.case_ids = []
        self.code_ids = []
        self.coder_names = []
        self.segments = []
        self.tableWidget_segments.setRowCount(0)
        self.label_corpus_info.setText("")
        self._update_selection_label()

    def _update_selection_label(self):
        if self.code_ids:
            codes_text = str(len(self.code_ids))
        elif self.case_ids:
            codes_text = _("all (case texts)")
        else:
            codes_text = _("all (whole documents)")
        parts = [
            _("Files: ") + (str(len(self.file_ids)) if self.file_ids else _("all")),
            _("Cases: ") + (str(len(self.case_ids)) if self.case_ids else _("all")),
            _("Codes: ") + codes_text,
            _("Coders: ") + (str(len(self.coder_names)) if self.coder_names else _("all")),
        ]
        self.label_selection.setText(" | ".join(parts))

    def get_segments(self) -> bool:
        """ Build the segment list from the current selection. Sets self.segments.
        Specific codes: their coded texts (filtered by files, cases and coders).
        All codes with selected cases: the texts assigned to those cases.
        Otherwise: the whole documents (filtered by files). """

        try:
            if self.code_ids:
                self.segments = build_segments(
                    self.app.conn,
                    file_ids=self.file_ids or None,
                    case_ids=self.case_ids or None,
                    code_ids=self.code_ids,
                    owner=self.coder_names or None,
                )
            elif self.case_ids:
                self.segments = build_case_segments(
                    self.app.conn, self.case_ids, file_ids=self.file_ids or None)
            else:
                self.segments = build_document_segments(
                    self.app.conn, file_ids=self.file_ids or None)
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        return True

    def get_lexical_table(self, min_freq: int = 1, variable_combo=None):
        """ Build (or rebuild) the lexical table from the current corpus and
        normalisation parameters. Sets self.lexical_table. The segments are
        rebuilt from the database on every call, so that changing the corpus
        parameters (language, stemming, selection) and pressing Calculate is
        always taken into account. variable_combo: the partition variable combo
        of the running analysis, whose reset is shown in a message. """

        if not self.get_segments():
            return None
        if not self.segments:
            Message(self.app, _("Nothing found"), _("No coded segments or documents found")).exec()
            return None
        try:
            self.lexical_table = build_lexical_table(
                self.segments,
                language=self.comboBox_language.currentText(),
                min_freq=min_freq,
                stem=self._use_stemming(),
                lemmatize=self._use_lemmatization(),
                function_words="supplementary",
            )
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return None
        self._refresh_variable_combos(variable_combo)
        return self.lexical_table

    def _refresh_variable_combos(self, variable_combo=None):
        """ Refill the partition variable combos after a corpus rebuild, keeping
        the current selection when it still exists. A reset variable is logged,
        and shown in a message when it belongs to variable_combo. """

        missing = set()
        missing_in_running_analysis = False
        for name in ("comboBox_stats_variable", "comboBox_ca_variable",
                     "comboBox_bertopic_variable"):
            combo = getattr(self, name, None)
            if combo is None:
                continue
            current = combo.currentData()
            self._fill_variable_combo(combo)
            if name == "comboBox_ca_variable":
                combo.insertItem(0, _("Segments"), "__segments__")
            if current:
                index = combo.findData(current)
                if index >= 0:
                    combo.setCurrentIndex(index)
                else:
                    missing.add(current)
                    missing_in_running_analysis = missing_in_running_analysis or combo is variable_combo
        if missing:
            msg = _("The selected partition variable is not in the current corpus and was reset: ") \
                + ", ".join(sorted(missing))
            self.parent_textEdit.append(msg)
            if missing_in_running_analysis:
                Message(self.app, _("Partition variable"), msg).exec()

    def build_corpus(self):
        """ Build the corpus, show a preview and the corpus size. """

        if not self.get_segments():
            return
        if not self.segments:
            Message(self.app, _("Nothing found"), _("No coded segments or documents found")).exec()
            return
        table = self.get_lexical_table(min_freq=1)
        self.tableWidget_segments.setRowCount(min(len(self.segments), 200))
        for row, segment in enumerate(self.segments[:200]):
            values = [segment["document"], segment["case"], segment["variables"].get("code", ""),
                      segment["text"][:120]]
            for col, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.tableWidget_segments.setItem(row, col, item)
        self.tableWidget_segments.resizeColumnsToContents()
        info = _("Segments: ") + str(len(self.segments))
        if table is not None:
            info += " | " + _("Forms: ") + str(len(table.forms)) \
                + " | " + _("Active forms: ") + str(len(table.active_forms)) \
                + " | " + _("Occurrences: ") + str(int(table.matrix.sum()))
        overlapping = count_overlapping_segments(self.segments) if self.code_ids else 0
        if overlapping:
            info += " | " + _("Overlapping segments: ") + str(overlapping)
        self.label_corpus_info.setText(info)
        msg = _("Corpus built: ") + info
        if overlapping:
            msg += "\n" + _("Some coded segments overlap: the words they share are counted once per segment. "
                            "Select specific coders or non-overlapping codes to avoid it.")
        self.parent_textEdit.append(msg)

    def available_variables(self):
        """ Variables of the current corpus, or of the project while no corpus has
        been built yet (so opening the dialog does not load every document). """

        if self.segments:
            return available_variables(self.segments)
        return self._project_variables()

    def _project_variables(self) -> list:
        variables = {"case", "code", "document"}
        if self.app.conn is None:
            return sorted(variables)
        cur = self.app.conn.cursor()
        cur.execute("select name, caseOrFile from attribute_type")
        for name, attribute_kind in cur.fetchall():
            if attribute_kind in ("file", "case"):
                variables.add(f"{attribute_kind}:{name}")
        return sorted(variables)

    def _fill_variable_combo(self, combo: QtWidgets.QComboBox):
        """ Fill a partition variable combo: "none" plus the corpus variables. """

        combo.clear()
        combo.addItem(_("None"), "")
        for variable in self.available_variables():
            combo.addItem(variable, variable)

    @staticmethod
    def _class_label(class_id) -> str:
        return _("Class") + f" {class_id}"

    @staticmethod
    def _topic_label(topic_id) -> str:
        return _("Topic") + f" {topic_id}"

    # --- Background calculations ---

    def _run_in_background(self, function, message: str):
        """ Run function in a worker thread while a cancellable busy dialog keeps the
        window responsive. Returns its result, re-raises its exception, or raises
        BackgroundCancelled. A cancelled calculation finishes in the background and
        its result is discarded. """

        if self._background_running:
            Message(self.app, _("Please wait"),
                    _("The previous calculation is still finishing in the background. Try again in a moment.")).exec()
            raise BackgroundCancelled()
        outcome = {}
        loop = QtCore.QEventLoop()
        # owned by the dialog, so it is never deleted from the worker thread
        relay = _BackgroundRelay(self)

        def store_outcome(result, exception):
            self._background_running = False
            relay.deleteLater()
            if exception is not None:
                outcome["error"] = exception
            else:
                outcome["result"] = result
            loop.quit()

        def calculate():
            # daemon thread: a cancelled calculation does not keep QualCoder alive on exit
            try:
                result, exception = function(), None
            except BaseException as err:
                result, exception = None, err
            try:
                relay.done.emit(result, exception)
            except RuntimeError:
                pass  # dialog closed after the calculation was cancelled

        relay.done.connect(store_outcome)
        progress = QtWidgets.QProgressDialog(message, _("Cancel"), 0, 0, self)
        progress.setWindowTitle(_("Lexicometry (text statistics)"))
        progress.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.canceled.connect(loop.quit)
        progress.rejected.connect(loop.quit)  # Escape key
        self._background_running = True
        threading.Thread(target=calculate, daemon=True).start()
        progress.show()
        loop.exec()
        progress.canceled.disconnect(loop.quit)
        progress.rejected.disconnect(loop.quit)
        progress.close()
        progress.deleteLater()
        if "error" in outcome:
            raise outcome["error"]
        if "result" not in outcome:
            self.parent_textEdit.append(_("Calculation cancelled."))
            raise BackgroundCancelled()
        return outcome["result"]

    # --- Settings each result depends on ---

    def _corpus_settings(self) -> tuple:
        coders = tuple(self.coder_names) if self.code_ids else ()  # coders only filter coded texts
        return (tuple(self.file_ids), tuple(self.case_ids), tuple(self.code_ids), coders,
                self.comboBox_language.currentText(), self._use_stemming(), self._use_lemmatization())

    def _statistics_settings(self) -> tuple:
        return self._corpus_settings() + (self.spinBox_stats_min_freq.value(),
                                          self.comboBox_stats_variable.currentData() or None,
                                          self.doubleSpinBox_spec_p.value(),
                                          self.comboBox_spec_method.currentData())

    def _ca_settings(self) -> tuple:
        return self._corpus_settings() + (self.spinBox_ca_min_freq.value(),
                                          self.comboBox_ca_variable.currentData() or None)

    def _similarity_settings(self) -> tuple:
        return self._corpus_settings() + (self.spinBox_graph_min_freq.value(),
                                          self.comboBox_sim_method.currentData(),
                                          self.doubleSpinBox_sim_threshold.value(),
                                          self.checkBox_sim_communities.isChecked(),
                                          self.comboBox_sim_halo.currentText() or None)

    def _reinert_settings(self) -> tuple:
        return self._corpus_settings() + (self.spinBox_reinert_size.value(),
                                          self.spinBox_reinert_min_freq.value(),
                                          self.spinBox_reinert_max_classes.value(),
                                          self.spinBox_reinert_min_size.value())

    def _bertopic_settings(self) -> tuple:
        unit = self.comboBox_bertopic_unit.currentData()
        uci_size = self.spinBox_reinert_size.value() if unit == "uci" else None
        if unit == "documents":  # whole documents only depend on the file selection
            corpus = (tuple(self.file_ids), self.comboBox_language.currentText(), self._use_stemming(),
                      self._use_lemmatization())
        else:
            corpus = self._corpus_settings()
        return corpus + (unit, uci_size,
                                          self.comboBox_bertopic_model.currentText().strip(),
                                          self.spinBox_bertopic_min_size.value(),
                                          self.spinBox_bertopic_top_words.value())

    def _is_result_current(self, name: str, settings: tuple) -> bool:
        return self._result_settings.get(name) == settings

    def _ensure_statistics_current(self) -> bool:
        if not self._is_result_current("statistics", self._statistics_settings()):
            return self.run_statistics()
        return self.descstats is not None

    def _ensure_ca_current(self) -> bool:
        if not self._is_result_current("ca", self._ca_settings()):
            return self.run_ca()
        return self.ca_result is not None

    def _ensure_similarity_current(self) -> bool:
        if not self._is_result_current("similarity", self._similarity_settings()):
            return self.run_similarity()
        return self.similarity_graph is not None

    def _ensure_reinert_current(self) -> bool:
        if not self._is_result_current("reinert", self._reinert_settings()):
            return self.run_reinert()
        return self.reinert_result is not None

    def _ensure_bertopic_current(self) -> bool:
        if not self._is_result_current("bertopic", self._bertopic_settings()):
            return self.run_bertopic()
        return self.bertopic_result is not None

    # --- Statistics tab ---

    def run_statistics(self) -> bool:
        """ Calculate the descending statistics and, when a partition variable is
        selected, the chi-square specificities, both from the same lexical table,
        and show them in a single report. Returns True on success. """

        self.descstats = None
        self.specificites_results = None
        self._result_settings.pop("statistics", None)
        self.textBrowser_stats.clear()
        min_freq = self.spinBox_stats_min_freq.value()
        table = self.get_lexical_table(min_freq=min_freq, variable_combo=self.comboBox_stats_variable)
        if table is None:
            return False
        # read after the rebuild: the variable combo may have been refilled
        settings = self._statistics_settings()
        variable = self.comboBox_stats_variable.currentData() or None
        p_threshold = self.doubleSpinBox_spec_p.value()
        method = self.comboBox_spec_method.currentData()
        try:
            descstats = descendant_statistics(table, variable=variable)
            specificites_results = None
            if variable:
                specificites_results = specificities(table, variable, min_freq=min_freq,
                                                     p_threshold=p_threshold, method=method)
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        self.descstats = descstats
        self.specificites_results = specificites_results
        self.statistics_variable = variable
        self.statistics_p_threshold = p_threshold
        self.statistics_method = method
        self._result_settings["statistics"] = settings
        msg = (_("Text statistics: ") + _("Segments: ") + str(len(table.segment_texts))
               + " | " + _("Occurrences: ") + str(descstats["total_occurrences"])
               + " | " + _("Forms: ") + str(descstats["distinct_forms"]))
        if variable:
            msg += "\n" + _("Specificities: ") + str(len(specificites_results)) + " " \
                + _("rows for variable ") + variable
        self.parent_textEdit.append(msg)
        self.textBrowser_stats.setHtml(statistics_html(
            descstats, specificites_results, variable=variable, p_threshold=p_threshold, method=method))
        return True

    def _descstats_csv_rows(self):
        rows = [[_("Form"), _("Frequency"), _("%"), _("Type")]]
        rows += frequency_rows(self.descstats, with_type=True)
        rows.append([])
        rows.append([_("Hapax")])
        rows += hapax_rows(self.descstats)
        if self.descstats["by_variable"]:
            rows.append([])
            rows.append([_("Category"), _("Segments"), _("Occurrences"), _("Distinct forms")])
            rows += variable_rows(self.descstats)
        return rows

    def export_descstats_csv(self):
        if not self._ensure_statistics_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Text_statistics.csv")
        filepath = e.filepath
        if filepath is None:
            return
        with open(filepath, "w", encoding="utf-8-sig", newline="") as file_:
            csv.writer(file_).writerows(self._descstats_csv_rows())
        msg = _("Text statistics CSV exported to: ") + filepath
        Message(self.app, _("CSV export"), msg).exec()
        self.parent_textEdit.append(msg)

    def export_descstats_html(self):
        """ Export the report shown in the Statistics tab (with the specificities
        when a partition variable is selected). """

        if not self._ensure_statistics_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Text_statistics.html")
        filepath = e.filepath
        if filepath is None:
            return
        with open(filepath, "w", encoding="utf-8") as file_:
            file_.write(statistics_html(self.descstats, self.specificites_results,
                                        variable=self.statistics_variable,
                                        p_threshold=self.statistics_p_threshold,
                                        method=self.statistics_method))
        msg = _("Text statistics HTML exported to: ") + filepath
        Message(self.app, _("HTML export"), msg).exec()
        self.parent_textEdit.append(msg)

    def export_descstats_odt(self):
        """ Export the report shown in the Statistics tab (with the specificities
        when a partition variable is selected). """

        if not self._ensure_statistics_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Text_statistics.odt")
        filepath = e.filepath
        if filepath is None:
            return
        try:
            doc = descstats_odt(self.descstats, variable=self.statistics_variable,
                                specificities=self.specificites_results,
                                p_threshold=self.statistics_p_threshold,
                                method=self.statistics_method)
            doc.save(filepath)
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return
        msg = _("Text statistics ODT exported to: ") + filepath
        Message(self.app, _("ODT export"), msg).exec()
        self.parent_textEdit.append(msg)

    def _ensure_specificities_current(self) -> bool:
        if not self.comboBox_stats_variable.currentData():
            Message(self.app, _("No variable"), _("Select a partition variable")).exec()
            return False
        return self._ensure_statistics_current() and self.specificites_results is not None

    def export_specificites_csv(self):
        if not self._ensure_specificities_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Specificities.csv")
        filepath = e.filepath
        if filepath is None:
            return
        with open(filepath, "w", encoding="utf-8-sig", newline="") as file_:
            writer = csv.writer(file_)
            writer.writerow([_("Form"), _("Category"), _("Count"), _("Expected count"), "chi2",
                             _("Signed value"), "p"])
            writer.writerows(specificity_rows(self.specificites_results))
        msg = _("Specificities CSV exported to: ") + filepath
        Message(self.app, _("CSV export"), msg).exec()
        self.parent_textEdit.append(msg)

    def export_specificites_html(self):
        if not self._ensure_specificities_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Specificities.html")
        filepath = e.filepath
        if filepath is None:
            return
        with open(filepath, "w", encoding="utf-8") as file_:
            file_.write(specificites_html(self.specificites_results, variable=self.statistics_variable,
                                          p_threshold=self.statistics_p_threshold,
                                          method=self.statistics_method))
        msg = _("Specificities HTML exported to: ") + filepath
        Message(self.app, _("HTML export"), msg).exec()
        self.parent_textEdit.append(msg)

    def export_iramuteq_dialog(self):
        """ Export the current corpus (coded segments, case texts or whole documents,
        as for the analyses) in the IRaMuTeQ text format: each segment is preceded
        by a "****" line with the starred variables (*code_<modality>, *cas_<modality>,
        *doc_<modality>, and one *<attribute>_<modality> per file/case attribute). """

        if not self.get_segments():  # always rebuild: the selection may have changed
            return
        if not self.segments:
            Message(self.app, _("Nothing found"), _("No coded segments or documents found")).exec()
            return
        filepath = select_file_to_save(self.app, "IRaMuTeQ_corpus.txt", _("Save IRaMuTeQ file"),
                                       "Text Files (*.txt)", self)
        if not filepath:
            return
        try:
            count = export_iramuteq(self.segments, filepath)
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return
        msg = _("Corpus exported in IRaMuTeQ format: ") + f"{filepath} ({count} " + _("segments") + ")"
        Message(self.app, _("IRaMuTeQ export"), msg).exec()
        self.parent_textEdit.append(msg)

    # --- Correspondence tab ---

    def run_ca(self) -> bool:
        """ Correspondence analysis of the lexical table (forms x variable
        modalities, or forms x segments) and display of the factor map.
        Returns True on success. """

        self._clear_ca_result()
        table = self.get_lexical_table(min_freq=self.spinBox_ca_min_freq.value(),
                                       variable_combo=self.comboBox_ca_variable)
        if table is None:
            return False
        settings = self._ca_settings()
        variable = self.comboBox_ca_variable.currentData()
        if not variable:
            Message(self.app, _("No variable"), _("Select a partition variable")).exec()
            return False
        try:
            if variable == "__segments__":
                matrix = table.active_matrix
                row_labels = list(table.active_forms)
                col_labels = [_("seg") + str(i + 1) for i in range(matrix.shape[1])]
            else:
                row_labels, col_labels, matrix = lexical_table_by_variable(table, variable)
            result = correspondence_analysis(matrix, row_labels=row_labels, col_labels=col_labels)
            figure = plot_ca(result, axes=(0, 1))
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        self.ca_result, self.ca_figure = result, figure
        self._result_settings["ca"] = settings
        n_axes = len(result["eigenvalues"])
        self.tableWidget_ca.setRowCount(n_axes)
        for axis in range(n_axes):
            values = [axis + 1, round(float(result["eigenvalues"][axis]), 6),
                      round(float(result["percent"][axis]), 2), round(float(result["cumulative"][axis]), 2)]
            for col, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.tableWidget_ca.setItem(axis, col, item)
        self.tableWidget_ca.resizeColumnsToContents()
        self.label_ca_info.setText(
            _("Total inertia: ") + f"{result['inertia']:.6f} | " + _("Forms: ") + str(len(result["row_labels"]))
            + " | " + _("Columns: ") + str(len(result["col_labels"])))
        msg = _("Correspondence analysis: ") + str(n_axes) + " " + _("axes")
        self.parent_textEdit.append(msg)
        self._embed_figure("widget_ca_plot", self.ca_figure, "_ca_canvas")
        return True

    def _clear_ca_result(self):
        self.ca_result = None
        self.ca_figure = None
        self._result_settings.pop("ca", None)
        self.tableWidget_ca.setRowCount(0)
        self.label_ca_info.setText("")
        self._remove_embedded_figure("_ca_canvas")

    def export_ca_csv(self):
        if not self._ensure_ca_current():
            return
        e = ExportDirectoryPathDialog(self.app, "correspondence_analysis_coordinates.csv")
        filepath = e.filepath
        if filepath is None:
            return
        result = self.ca_result
        n_axes = len(result["eigenvalues"])
        with open(filepath, "w", encoding="utf-8-sig", newline="") as file_:
            writer = csv.writer(file_)
            header = ([_("Form"), _("Frequency")] + [f"F{a + 1}" for a in range(n_axes)]
                      + [f"contrib{a + 1}" for a in range(n_axes)] + [f"cos2_{a + 1}" for a in range(n_axes)])
            writer.writerow(header)
            writer.writerows(ca_coordinate_rows(result, n_axes=n_axes))
            writer.writerow([])
            writer.writerow([_("Category"), _("Frequency")] + [f"G{a + 1}" for a in range(n_axes)])
            for k, label in enumerate(result["col_labels"]):
                writer.writerow([label, int(result["col_freq"][k])]
                                + [round(float(result["col_coords"][k, a]), 6) for a in range(n_axes)])
        msg = _("Correspondence analysis coordinates exported to: ") + filepath
        Message(self.app, _("CSV export"), msg).exec()
        self.parent_textEdit.append(msg)

    def export_ca_png(self):
        if not self._ensure_ca_current():
            return
        # fresh figure: one shown in a closed pop-out has lost its Qt canvas
        self._save_figure_png(plot_ca(self.ca_result, axes=(0, 1)), "correspondence_analysis_factor_map.png",
                              _("Correspondence analysis factor map exported to: "))

    # --- Reinert classification tab ---

    def run_reinert(self) -> bool:
        """ Reinert CHD on the corpus: text segmentation, forms x text segments
        matrix of the active forms, then top-down dichotomic classification
        maximizing the chi-square between classes. Returns True on success. """

        settings = self._reinert_settings()
        if not self.get_segments():  # always rebuild: the selection may have changed
            self._clear_reinert_result()
            return False
        if not self.segments:
            self._clear_reinert_result()
            Message(self.app, _("Nothing found"), _("No coded segments or documents found")).exec()
            return False
        segments = list(self.segments)
        parameters = {
            "size": self.spinBox_reinert_size.value(),
            "min_freq": self.spinBox_reinert_min_freq.value(),
            "max_classes": self.spinBox_reinert_max_classes.value(),
            "min_class_size": self.spinBox_reinert_min_size.value(),
            "language": self.comboBox_language.currentText(),
            "stem": self._use_stemming(),
            "lemmatize": self._use_lemmatization(),
            "function_words": "supplementary",
        }
        try:
            result = self._run_in_background(lambda: reinert_from_segments(segments, **parameters),
                                             _("Calculating the Reinert classification - please wait..."))
        except BackgroundCancelled:
            return False
        except Exception as err:
            self._clear_reinert_result()
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        self._clear_reinert_result()
        self.reinert_result = result
        self._result_settings["reinert"] = settings
        for cls in result["classes"]:
            top_forms = ", ".join(p["forme"] for p in cls["profile"][:5])
            item = QtWidgets.QTreeWidgetItem([self._class_label(cls['id']), str(cls["size"]),
                                              f"{cls['chi2']:.2f}", top_forms])
            item.setData(0, QtCore.Qt.ItemDataRole.UserRole, cls["id"])
            self.treeWidget_reinert.addTopLevelItem(item)
        self.treeWidget_reinert.resizeColumnToContents(0)
        first_class = self.treeWidget_reinert.topLevelItem(0)
        if first_class is not None:
            self.treeWidget_reinert.setCurrentItem(first_class)
            self.reinert_class_selected(first_class, 0)
        self._show_reinert_view()
        self.label_reinert_info.setText(
            _("Classes: ") + str(result["n_classes"])
            + " | " + _("Text segments: ") + str(len(result["uci_texts"]))
            + " | " + _("Classified: ") + f"{result['n_classified']}/{len(result['uci_texts'])} "
            + f"({result['classified_percent']:.1f}%)"
            + " | chi2 = " + f"{result['chi2']:.2f}" + " (df = " + str(result["df"])
            + ", " + _("chi2/df ratio: ") + f"{result['chi2_ratio']:.3f}" + ")")
        msg = _("Reinert classification: ") + str(result["n_classes"]) + " " + _("classes")
        self.parent_textEdit.append(msg)
        return True

    def _clear_reinert_result(self):
        self.reinert_result = None
        self._result_settings.pop("reinert", None)
        self.treeWidget_reinert.clear()
        self.tableWidget_reinert_profile.setRowCount(0)
        self.textBrowser_reinert_uci.clear()
        self.label_reinert_info.setText("")
        self._remove_embedded_figure("_reinert_dendro_canvas")
        self._remove_embedded_figure("_reinert_ca_canvas")
        self._reinert_ca_figure = None

    def reinert_class_selected(self, item, _column):
        class_id = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        if self.reinert_result is None or class_id is None:
            return
        cls = next((c for c in self.reinert_result["classes"] if c["id"] == class_id), None)
        if cls is None:
            return
        self.tableWidget_reinert_profile.setRowCount(len(cls["profile"]))
        for row, p in enumerate(cls["profile"]):
            values = [p["forme"], p["frequence"], round(p["chi2"], 4), round(p["valeur"], 4)]
            for col, value in enumerate(values):
                cell = QtWidgets.QTableWidgetItem(str(value))
                cell.setFlags(cell.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                if col == 3 and p["valeur"] != 0:
                    cell.setForeground(QtGui.QBrush(QtGui.QColor("#0a7d00" if p["valeur"] > 0 else "#b00000")))
                self.tableWidget_reinert_profile.setItem(row, col, cell)
        self.tableWidget_reinert_profile.resizeColumnsToContents()
        self.textBrowser_reinert_uci.setPlainText(
            "\n\n".join(rep["text"] for rep in cls["representative_ucis"]))

    def export_reinert_csv(self):
        if not self._ensure_reinert_current():
            return
        e = ExportDirectoryPathDialog(self.app, "Reinert_classification.csv")
        filepath = e.filepath
        if filepath is None:
            return
        result = self.reinert_result
        with open(filepath, "w", encoding="utf-8-sig", newline="") as file_:
            writer = csv.writer(file_)
            writer.writerow([_("Classes"), result["n_classes"]])
            writer.writerow(["chi2", round(result["chi2"], 6), "df", result["df"],
                             _("chi2/df ratio"), round(result["chi2_ratio"], 6)])
            writer.writerow([_("Classified text segments"), result["n_classified"],
                             _("Text segments"), len(result["uci_texts"]),
                             "%", round(result["classified_percent"], 2)])
            writer.writerow([])
            writer.writerow([_("Class"), _("Text segments"), "chi2", _("Characteristic forms")])
            for cls in result["classes"]:
                writer.writerow([self._class_label(cls['id']), cls["size"], round(cls["chi2"], 6),
                                 " | ".join(f"{p['forme']} ({p['valeur']:.2f})" for p in cls["profile"][:20])])
            writer.writerow([])
            writer.writerow([_("Class"), _("Form"), _("Frequency"), "chi2", _("Signed value")])
            for cls in result["classes"]:
                for p in cls["profile"]:
                    writer.writerow([self._class_label(cls['id']), p["forme"], p["frequence"],
                                     round(p["chi2"], 6), round(p["valeur"], 6)])
            writer.writerow([])
            writer.writerow([_("Class"), _("Representative text segments")])
            for cls in result["classes"]:
                for rep in cls["representative_ucis"]:
                    writer.writerow([self._class_label(cls['id']), rep["text"]])
        msg = _("Reinert classification exported to: ") + filepath
        Message(self.app, _("CSV export"), msg).exec()
        self.parent_textEdit.append(msg)

    def show_reinert_dendrogram(self):
        """ Show the dendrogram of the CHD binary tree (leaves = classes, internal
        nodes at height = chi2 of the split) in the Reinert tab. """

        if not self._ensure_reinert_current():
            return
        self._draw_reinert_dendrogram()
        self.tabWidget_reinert_views.setCurrentWidget(self.page_reinert_dendrogram)

    def show_reinert_ca(self):
        """ Show the correspondence analysis of forms x classes in the Reinert tab. """

        if not self._ensure_reinert_current():
            return
        self._draw_reinert_ca()
        self.tabWidget_reinert_views.setCurrentWidget(self.page_reinert_map)

    def _show_reinert_view(self, _index=None):
        """ Draws the chart of the selected view the first time it is shown. """

        if self.reinert_result is None:
            return
        page = self.tabWidget_reinert_views.currentWidget()
        if page is self.page_reinert_dendrogram:
            self._draw_reinert_dendrogram()
        elif page is self.page_reinert_map:
            self._draw_reinert_ca()

    def _draw_reinert_dendrogram(self):
        if self._reinert_dendro_canvas is None:
            self._embed_figure("widget_reinert_dendro_plot", draw_dendrogram(self.reinert_result),
                               "_reinert_dendro_canvas")

    def _draw_reinert_ca(self):
        if self._reinert_ca_canvas is None:
            self._reinert_ca_figure = plot_ca(self.reinert_result["ca"], axes=(0, 1))
            self._embed_figure("widget_reinert_ca_plot", self._reinert_ca_figure, "_reinert_ca_canvas")

    def export_reinert_dendrogram_png(self):
        if not self._ensure_reinert_current():
            return
        self._save_figure_png(draw_dendrogram(self.reinert_result), "Reinert_dendrogram.png",
                              _("Reinert dendrogram exported to: "))

    def export_reinert_ca_png(self):
        if not self._ensure_reinert_current():
            return
        self._save_figure_png(plot_ca(self.reinert_result["ca"], axes=(0, 1)), "Reinert_factor_map.png",
                              _("Reinert factor map exported to: "))

    # --- Topics tab ---

    def run_bertopic(self) -> bool:
        """ BERTopic-style analysis of the corpus: BERT embeddings
        (sentence-transformers), clustering, c-TF-IDF topic words.
        Returns True on success. """

        settings = self._bertopic_settings()
        model_name = self.comboBox_bertopic_model.currentText().strip() or DEFAULT_MODEL
        if not self._check_embedding_model(model_name):
            self._clear_bertopic_result()
            return False
        unit = self.comboBox_bertopic_unit.currentData()
        try:
            if unit == "documents":
                segments = build_document_segments(self.app.conn, file_ids=self.file_ids or None)
            elif self.get_segments():  # always rebuild: the selection may have changed
                segments = self.segments
                if unit == "uci":
                    segments = build_uci_segments(segments, size=self.spinBox_reinert_size.value())
            else:
                self._clear_bertopic_result()
                return False
        except Exception as err:
            self._clear_bertopic_result()
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        if not segments:
            self._clear_bertopic_result()
            Message(self.app, _("Nothing found"), _("No coded segments or documents found")).exec()
            return False
        parameters = {
            "model_name": model_name,
            "min_cluster_size": self.spinBox_bertopic_min_size.value(),
            "top_n": self.spinBox_bertopic_top_words.value(),
            "language": self.comboBox_language.currentText(),
            "stem": self._use_stemming(),
            "lemmatize": self._use_lemmatization(),
        }
        try:
            result = self._run_in_background(
                lambda: bertopic_analysis(segments, **parameters),
                _("Loading the BERT model and computing the topics - please wait..."))
        except BackgroundCancelled:
            return False
        except ModelNotDownloaded:
            self._clear_bertopic_result()
            self._offer_model_manager(model_name)
            return False
        except ImportError as err:
            self._clear_bertopic_result()
            logger.error(err)
            Message(self.app, _("BERT embeddings unavailable"),
                    _("BERTopic needs the sentence-transformers and torch packages "
                      "(pip install sentence-transformers torch).") + "\n" + str(err),
                    "warning").exec()
            return False
        except Exception as err:
            self._clear_bertopic_result()
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        self._clear_bertopic_result()
        self.bertopic_result = result
        self._bertopic_segment_variables = [segment["variables"] for segment in segments]
        self._result_settings["bertopic"] = settings
        self.tableWidget_bertopic.setRowCount(len(result["topics"]))
        for row, topic in enumerate(result["topics"]):
            words = ", ".join(f"{w} ({s:.3f})" for w, s in topic["top_words"])
            rep = topic["representative_texts"][0][:120] if topic["representative_texts"] else ""
            values = [self._topic_label(topic['topic']), topic["size"], words, rep]
            for col, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.tableWidget_bertopic.setItem(row, col, item)
        self._fit_table(self.tableWidget_bertopic)
        self.label_bertopic_info.setText(
            _("Documents: ") + str(result["n_docs"]) + " | " + _("Topics: ") + str(result["n_topics"])
            + " | " + _("Noise documents: ") + str(result["n_noise"]) + " | " + _("Unit: ")
            + self.comboBox_bertopic_unit.currentText() + " | " + _("Model: ") + result["model"])
        self._update_bertopic_distribution()
        self._show_bertopic_view()
        msg = "BERTopic: " + str(result["n_topics"]) + " " + _("topics") + " (" + model_name + ")"
        self.parent_textEdit.append(msg)
        return True

    # --- Embedding models ---

    def _show_model_download_status(self):
        """Icon and tooltip on each listed model telling whether it is on this computer. """

        for index in range(self.comboBox_bertopic_model.count()):
            name = self.comboBox_bertopic_model.itemText(index)
            downloaded = local_model_path(name) is not None
            self.comboBox_bertopic_model.setItemIcon(
                index, qta.icon("mdi6.check-circle-outline" if downloaded else "mdi6.cloud-download-outline"))
            self.comboBox_bertopic_model.setItemData(
                index, _("Downloaded") if downloaded else _("Not downloaded"), QtCore.Qt.ItemDataRole.ToolTipRole)

    def _open_model_manager(self):
        model_name = self.comboBox_bertopic_model.currentText().strip() or DEFAULT_MODEL
        DialogEmbeddingModels(self.app, model_name, self).exec()
        self._show_model_download_status()

    def _check_embedding_model(self, model_name: str) -> bool:
        """True when Topics can run: sentence-transformers is installed and the model is
        downloaded. Otherwise explains why, and offers the model manager. """

        if importlib.util.find_spec("sentence_transformers") is None:
            Message(self.app, _("BERT embeddings unavailable"),
                    _("BERTopic needs the sentence-transformers and torch packages "
                      "(pip install sentence-transformers torch)."), "warning").exec()
            return False
        if local_model_path(model_name) is None:
            return self._offer_model_manager(model_name)
        return True

    def _offer_model_manager(self, model_name: str) -> bool:
        """Says the model is missing and offers the model manager.
        Returns True if the model was downloaded from there. """

        answer = QtWidgets.QMessageBox.question(
            self, _("Model not downloaded"),
            _("The embedding model {name} is not on this computer. Topics does not download models on its own.\n"
              "Open the model manager to download it?").format(name=model_name))
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return False
        DialogEmbeddingModels(self.app, model_name, self).exec()
        self._show_model_download_status()
        return local_model_path(model_name) is not None

    def _clear_bertopic_result(self):
        self.bertopic_result = None
        self.bertopic_distribution = None
        self.bertopic_distribution_variable = None
        self._bertopic_segment_variables = []
        self._result_settings.pop("bertopic", None)
        self.tableWidget_bertopic.setRowCount(0)
        self.tableWidget_bertopic_dist.setRowCount(0)
        self.label_bertopic_info.setText("")
        self._remove_embedded_figure("_topics_canvas")
        self._remove_embedded_figure("_topics_dist_canvas")
        self._show_distribution_hint()

    def _update_bertopic_distribution(self):
        """ Topic distribution per modality of the selected variable, from the
        last BERTopic result (no new embeddings needed). """

        variable = self.comboBox_bertopic_variable.currentData() or None
        self.bertopic_distribution = None
        self.bertopic_distribution_variable = variable
        self.tableWidget_bertopic_dist.setRowCount(0)
        self._remove_embedded_figure("_topics_dist_canvas")
        self._show_distribution_hint()
        if not variable or self.bertopic_result is None:
            return
        try:
            self.bertopic_distribution = topic_by_variable(
                self.bertopic_result["labels"], self._bertopic_segment_variables, variable)
        except Exception as err:
            logger.error(err)
            self.bertopic_distribution = None
            return
        self._show_distribution_hint()
        modalities, topic_ids, counts = self.bertopic_distribution
        self.tableWidget_bertopic_dist.setColumnCount(1 + len(topic_ids))
        self.tableWidget_bertopic_dist.setHorizontalHeaderLabels(
            [variable] + [self._topic_label(topic) for topic in topic_ids])
        self.tableWidget_bertopic_dist.setRowCount(len(modalities))
        for i, modality in enumerate(modalities):
            item = QtWidgets.QTableWidgetItem(modality)
            item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            self.tableWidget_bertopic_dist.setItem(i, 0, item)
            for j in range(len(topic_ids)):
                cell = QtWidgets.QTableWidgetItem(str(int(counts[i, j])))
                cell.setFlags(cell.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.tableWidget_bertopic_dist.setItem(i, 1 + j, cell)
        self._fit_table(self.tableWidget_bertopic_dist)

    def _show_distribution_hint(self):
        """ A line of guidance instead of an empty table and chart. """

        has_values = bool(self.bertopic_distribution and self.bertopic_distribution[0])
        self.splitter_bertopic_dist.setVisible(has_values)
        self.label_bertopic_dist_hint.setVisible(not has_values)
        if self.bertopic_result is not None and self.bertopic_distribution_variable and not has_values:
            self.label_bertopic_dist_hint.setText(_("The selected variable has no values in the analysed units: ")
                                                  + self.bertopic_distribution_variable)
        else:
            self.label_bertopic_dist_hint.setText(
                _('Choose a variable in "Distribution by variable" to see how the topics spread across its values.'))

    def _ensure_bertopic_distribution_current(self) -> bool:
        """ Refresh the distribution when the variable changed since the last run.
        Returns False (with a message) when no variable is selected. """

        if self.bertopic_distribution_variable != (self.comboBox_bertopic_variable.currentData() or None):
            self._update_bertopic_distribution()
        if self.bertopic_distribution is None:
            Message(self.app, _("No variable"), _("Select a partition variable")).exec()
            return False
        if not self.bertopic_distribution[0]:
            Message(self.app, _("Partition variable"),
                    _("The selected variable has no values in the analysed units: ")
                    + self.bertopic_distribution_variable).exec()
            return False
        return True

    def show_bertopic_chart(self):
        """ Bar chart of the topic sizes in the Topics tab. """

        if not self._ensure_bertopic_current():
            return
        self._draw_topics_chart()
        self.tabWidget_bertopic_views.setCurrentWidget(self.page_bertopic_sizes)

    def show_bertopic_distribution(self):
        """ Stacked bar chart of the topic distribution per modality of the selected
        variable (code, case, document, attribute) in the Topics tab. """

        if not self._ensure_bertopic_current():
            return
        if not self._ensure_bertopic_distribution_current():
            return
        self._draw_topics_distribution()
        self.tabWidget_bertopic_views.setCurrentWidget(self.page_bertopic_distribution)

    def _show_bertopic_view(self, _index=None):
        """ Draws the chart of the selected view the first time it is shown. """

        if self.bertopic_result is None:
            return
        page = self.tabWidget_bertopic_views.currentWidget()
        if page is self.page_bertopic_sizes:
            self._draw_topics_chart()
        elif page is self.page_bertopic_distribution:
            self._draw_topics_distribution()

    def _bertopic_variable_changed(self):
        """ New distribution from the last result (no new embeddings needed). """

        if self.bertopic_result is None:
            return
        self._update_bertopic_distribution()
        self._show_bertopic_view()

    def _draw_topics_chart(self):
        if self._topics_canvas is None:
            self._embed_figure("widget_topics_plot", plot_topic_sizes(self.bertopic_result), "_topics_canvas")

    def _draw_topics_distribution(self):
        """ Silent when no variable is selected: the view stays empty. """

        if self._topics_dist_canvas is not None or not self.bertopic_distribution:
            return
        modalities, topic_ids, counts = self.bertopic_distribution
        if not modalities:
            return
        self._embed_figure("widget_topics_dist_plot", plot_topic_distribution(modalities, topic_ids, counts),
                           "_topics_dist_canvas")

    def export_topics_chart_png(self):
        if not self._ensure_bertopic_current():
            return
        self._save_figure_png(plot_topic_sizes(self.bertopic_result), "Topic_sizes.png",
                              _("Topic sizes chart exported to: "))

    def export_topics_distribution_png(self):
        if not self._ensure_bertopic_current() or not self._ensure_bertopic_distribution_current():
            return
        modalities, topic_ids, counts = self.bertopic_distribution
        self._save_figure_png(plot_topic_distribution(modalities, topic_ids, counts), "Topic_distribution.png",
                              _("Topic distribution chart exported to: "))

    def export_bertopic_csv(self):
        if not self._ensure_bertopic_current():
            return
        if self.bertopic_distribution_variable != (self.comboBox_bertopic_variable.currentData() or None):
            self._update_bertopic_distribution()
        e = ExportDirectoryPathDialog(self.app, "BERTopic_topics.csv")
        filepath = e.filepath
        if filepath is None:
            return
        result = self.bertopic_result
        with open(filepath, "w", encoding="utf-8-sig", newline="") as file_:
            writer = csv.writer(file_)
            writer.writerow([_("Model"), result["model"]])
            writer.writerow([_("Unit of analysis"), self.comboBox_bertopic_unit.currentText()])
            writer.writerow([_("Documents"), result["n_docs"], _("Topics"), result["n_topics"],
                             _("Noise documents"), result["n_noise"]])
            writer.writerow([])
            writer.writerow([_("Topic"), _("Size"), _("Top words"), _("Representative segment")])
            for topic in result["topics"]:
                words = " | ".join(f"{w} ({s:.4f})" for w, s in topic["top_words"])
                rep = topic["representative_texts"][0] if topic["representative_texts"] else ""
                writer.writerow([self._topic_label(topic['topic']), topic["size"], words, rep])
            if self.bertopic_distribution is not None:
                modalities, topic_ids, counts = self.bertopic_distribution
                writer.writerow([])
                writer.writerow([_("Distribution by variable") + ": " + self.bertopic_distribution_variable]
                                + [self._topic_label(topic) for topic in topic_ids])
                for i, modality in enumerate(modalities):
                    writer.writerow([modality] + [int(c) for c in counts[i]])
        msg = _("BERTopic topics exported to: ") + filepath
        Message(self.app, _("CSV export"), msg).exec()
        self.parent_textEdit.append(msg)

    # --- Similarity tab ---

    def run_similarity(self) -> bool:
        """ Build the co-occurrence similarity graph and show it in the Similarity tab.
        Returns True on success. """

        self._clear_similarity_result()
        table = self.get_lexical_table(min_freq=1)
        if table is None:
            return False
        halo = self.comboBox_sim_halo.currentText() or None
        try:
            labels, cooc, doc_freq, freq = cooccurrence(
                table, min_freq=self.spinBox_graph_min_freq.value())
            sim = similarity_matrix(labels, cooc, doc_freq, len(table.segment_texts),
                                    method=self.comboBox_sim_method.currentData())
            graph = build_graph(labels, sim, freq,
                                threshold=self.doubleSpinBox_sim_threshold.value())
            communities = []
            if self.checkBox_sim_communities.isChecked():
                communities = detect_communities(graph, seed=42)
            figure = draw_similarity_graph(graph, halo=halo)
        except Exception as err:
            logger.error(err)
            Message(self.app, _("Error"), str(err), "warning").exec()
            return False
        self.similarity_graph, self.similarity_communities, self.similarity_figure = graph, communities, figure
        edges = sorted(graph.edges(data=True), key=lambda e: -e[2]["weight"])[:20]
        lines = [f"{u} - {v}: {data['weight']:.3f}" for u, v, data in edges]
        info = _("Nodes: ") + str(graph.number_of_nodes()) + " | " + _("Edges: ") + str(graph.number_of_edges())
        if communities:
            info += " | " + _("Communities: ") + str(len(communities))
            for i, community in enumerate(communities):
                lines.append(_("Community") + f" {i + 1}: " + ", ".join(sorted(community)))
        self.textBrowser_sim.setPlainText("\n".join(lines))
        self.label_sim_info.setText(info)
        # refill the halo combo with the graph forms, keeping the current selection if possible
        freqs = nx.get_node_attributes(graph, "freq")
        self.comboBox_sim_halo.blockSignals(True)
        self.comboBox_sim_halo.clear()
        self.comboBox_sim_halo.addItem("")
        for node in sorted(graph.nodes, key=lambda n: -freqs.get(n, 0)):
            self.comboBox_sim_halo.addItem(node)
        if halo:
            index = self.comboBox_sim_halo.findText(halo)
            if index >= 0:
                self.comboBox_sim_halo.setCurrentIndex(index)
        self.comboBox_sim_halo.blockSignals(False)
        # a halo form missing from the new graph is dropped from the combo and the drawing
        self.similarity_halo = self.comboBox_sim_halo.currentText() or None
        self._result_settings["similarity"] = self._similarity_settings()
        msg = _("Similarity graph: ") + str(graph.number_of_nodes()) + " " + _("nodes") + ", " \
            + str(graph.number_of_edges()) + " " + _("edges")
        self.parent_textEdit.append(msg)
        self._embed_figure("widget_sim_plot", figure, "_sim_canvas")
        return True

    def _clear_similarity_result(self):
        self.similarity_graph = None
        self.similarity_communities = []
        self.similarity_figure = None
        self._result_settings.pop("similarity", None)
        self.textBrowser_sim.clear()
        self.label_sim_info.setText("")
        self._remove_embedded_figure("_sim_canvas")

    def export_similarity_png(self):
        if not self._ensure_similarity_current():
            return
        # fresh figure: one shown in a closed pop-out has lost its Qt canvas
        self._save_figure_png(draw_similarity_graph(self.similarity_graph, halo=self.similarity_halo),
                              "Similarity_graph.png", _("Similarity graph exported to: "))

    def _save_figure_png(self, figure, filename: str, message: str):
        """ Ask where to save a figure as PNG, save it and report it. """

        e = ExportDirectoryPathDialog(self.app, filename)
        filepath = e.filepath
        if filepath is None:
            return
        figure.savefig(filepath, dpi=150)
        msg = message + filepath
        Message(self.app, _("PNG export"), msg).exec()
        self.parent_textEdit.append(msg)


class DialogFigure(QtWidgets.QDialog):
    """ Non-blocking dialog showing a matplotlib Figure (canvas + Save PNG button). """

    def __init__(self, app, figure, title=""):
        QtWidgets.QDialog.__init__(self)
        self.app = app
        self.figure = figure
        self.setWindowTitle(title)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QtWidgets.QVBoxLayout(self)
        self.canvas = FigureCanvas(figure)
        layout.addWidget(self.canvas)
        buttons = QtWidgets.QHBoxLayout()
        self.pushButton_save = QtWidgets.QPushButton("")
        self.pushButton_save.setIcon(qta.icon("mdi6.image-outline"))
        self.pushButton_save.setToolTip(_("Save PNG"))
        # same square icon-button size as the .ui dialogs (32x32)
        self.pushButton_save.setMinimumSize(32, 32)
        self.pushButton_save.setMaximumSize(32, 32)
        self.pushButton_save.clicked.connect(self.save_png)
        buttons.addWidget(self.pushButton_save)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.resize(900, 700)

    def save_png(self):
        filepath = select_file_to_save(self.app, "Figure.png", _("Save figure"), "PNG (*.png)", self)
        if filepath:
            self.figure.savefig(filepath, dpi=150)
            Message(self.app, _("Figure saved"), _("Figure saved to: ") + filepath).exec()
