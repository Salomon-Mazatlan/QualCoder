"""Tests for the Charts report: static drawing of the preview, export names and the relation rules of the matrix."""

import base64
import builtins
from itertools import product
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

builtins._ = getattr(builtins, '_', lambda value: value)

from matplotlib.figure import Figure
import openpyxl
from PIL import Image
import plotly.express as px
import plotly.graph_objects as go
from PyQt6 import QtWidgets

from qualcoder.chart_preview import figure_tables, image_figure, matplotlib_figure, preferred_size
from qualcoder.GUI.base64_droidsansmono_helper import DroidSansMono
from qualcoder.report_relations import code_relation_type, DialogReportRelations
from qualcoder.simple_wordcloud import Wordcloud
from qualcoder.view_charts import ViewCharts

NAMES = ["Joy", "Fear", "Home"]
COUNTS = [5, 3, 2]


def hierarchy_figure(trace_class):
    return go.Figure(trace_class(ids=["Emotions", "Emotions/Joy", "Emotions/Fear"], labels=["Emotions", "Joy", "Fear"],
                                 parents=["", "Emotions", "Emotions"], values=[8, 5, 3], branchvalues="total"))


def sample_figures():
    """One small plotly figure for each kind of chart of the report."""

    return {
        "bar": px.bar(x=COUNTS, y=NAMES, orientation="h", title="Code count<br><sup>Coders: all"),
        "stacked bar": px.bar(x=["File 1", "File 1", "File 2"], y=COUNTS, color=["Joy", "Fear", "Joy"]),
        "pie": px.pie(values=COUNTS, names=NAMES),
        "histogram": px.histogram(x=[21, 28, 28, 35]),
        "heatmap": px.imshow([[1, 0, 2], [0, 3, 1]], x=["File 1", "File 2", "File 3"], y=["Joy", "Fear"]),
        "radar": go.Figure(go.Scatterpolar(r=COUNTS + COUNTS[:1], theta=NAMES + NAMES[:1], fill="toself")),
        "matrix": go.Figure(go.Scatter(x=["File 1", "File 2", "File 1"], y=["Joy", "Joy", "Fear"], mode="markers+text",
                                       marker=dict(size=[20, 12, 16], color=["#F2A200", "#F2A200", "#81BEF7"]),
                                       text=["5", "2", "3"])),
        "history": go.Figure(go.Scatter(x=["2026-03-01", "2026-03-04 10:30:00"], y=["Joy", "Fear"], mode="markers",
                                        marker=dict(symbol="diamond", size=12))),
        "sunburst": hierarchy_figure(go.Sunburst),
        "treemap": hierarchy_figure(go.Treemap),
        "icicle": hierarchy_figure(go.Icicle),
        "sankey": go.Figure(go.Sankey(node=dict(label=["Joy", "Fear", "Case 1", "Case 2"]),
                                      link=dict(source=[0, 0, 1], target=[2, 3, 2], value=[4, 1, 3]))),
    }


class TestChartPreview(TestCase):

    def test_every_chart_of_the_report_has_a_static_drawing(self):
        for name, plotly_figure in sample_figures().items():
            with self.subTest(chart=name):
                figure = matplotlib_figure(plotly_figure, 6.0, 4.0)
                self.assertIsInstance(figure, Figure)
                drawn = [len(ax.patches) + len(ax.collections) + len(ax.lines) + len(ax.images) for ax in figure.axes]
                self.assertGreater(sum(drawn), 0)

    def test_title_is_drawn_without_html(self):
        figure = matplotlib_figure(sample_figures()["bar"])
        self.assertEqual("Code count\nCoders: all", figure.get_suptitle())

    def test_history_reads_dates_with_and_without_time(self):
        figure = matplotlib_figure(sample_figures()["history"])
        points = figure.axes[0].collections[0].get_offsets()
        self.assertEqual(2, len(points))
        self.assertLess(points[0][0], points[1][0])

    def test_chart_without_a_static_drawing_is_refused(self):
        with self.assertRaises(ValueError):
            matplotlib_figure(go.Figure(go.Box(y=[1, 2, 3])))
        with self.assertRaises(ValueError):
            matplotlib_figure(go.Figure())

    def test_many_codes_ask_for_a_taller_drawing(self):
        few = px.bar(x=COUNTS, y=NAMES, orientation="h")
        names = [f"Code {number}" for number in range(80)]
        many = px.bar(x=list(range(80)), y=names, orientation="h")
        self.assertGreater(preferred_size(many)[1], preferred_size(few)[1])
        self.assertGreater(preferred_size(many)[1], 1000)
        self.assertEqual((0, 0), preferred_size(sample_figures()["pie"]))

    def test_sankey_with_many_nodes_keeps_its_bands(self):
        count = 80
        labels = [f"Code {number}" for number in range(count)] + ["Case 1", "Case 2"]
        targets = [count + number % 2 for number in range(count)]
        values = [1 + number % 3 for number in range(count)]
        figure = matplotlib_figure(go.Figure(go.Sankey(
            node=dict(label=labels), link=dict(source=list(range(count)), target=targets, value=values))))
        ax = figure.axes[0]
        heights = [patch.get_height() for patch in ax.patches if hasattr(patch, "get_height")]
        self.assertEqual(count + 2, len(heights))
        self.assertTrue(all(height > 0 for height in heights))


class TestChartDataTables(TestCase):

    def test_every_chart_with_values_gives_a_data_table(self):
        for name, plotly_figure in sample_figures().items():
            with self.subTest(chart=name):
                tables = figure_tables(plotly_figure)
                if name == "history":
                    self.assertEqual([], tables)
                    continue
                sheet, headers, rows = tables[0]
                self.assertEqual("Data", sheet)
                self.assertTrue(rows)
                self.assertTrue(all(len(row) == len(headers) for row in rows))

    def test_bars_give_names_and_values(self):
        figure = px.bar(x=COUNTS, y=NAMES, orientation="h", labels={"x": "Count", "y": "Code names"})
        figure.update_traces(marker=dict(color=["#F2A200", "#81BEF7", "#9FF781"]))
        self.assertEqual([("Data", ["Code names", "Count", "Colour"],
                           [["Joy", 5, "#F2A200"], ["Fear", 3, "#81BEF7"], ["Home", 2, "#9FF781"]])],
                         figure_tables(figure))

    def test_stacked_bars_give_a_long_table_and_a_matrix(self):
        figure = px.bar(x=["File 1", "File 1", "File 2"], y=COUNTS, color=["Joy", "Fear", "Joy"],
                        labels={"x": "Files", "y": "Counts", "color": "Codes"})
        data, matrix = figure_tables(figure)
        self.assertEqual(("Data", ["Files", "Codes", "Counts"]), data[:2])
        self.assertCountEqual([["File 1", "Joy", 5], ["File 1", "Fear", 3], ["File 2", "Joy", 2]], data[2])
        self.assertEqual(("Matrix", ["Files", "Joy", "Fear"], [["File 1", 5, 3], ["File 2", 2, 0]]), matrix)

    def test_pie_adds_the_percent_of_each_code(self):
        table = figure_tables(px.pie(values=COUNTS, names=NAMES))[0]
        self.assertEqual(["Code", "Value", "Percent"], table[1])
        self.assertEqual([["Joy", 5, 50], ["Fear", 3, 30], ["Home", 2, 20]], table[2])

    def test_radar_leaves_out_the_point_that_closes_the_outline(self):
        table = figure_tables(sample_figures()["radar"])[0]
        self.assertEqual([["Joy", 5], ["Fear", 3], ["Home", 2]], table[2])

    def test_heatmap_of_codes_by_codes_names_both_columns(self):
        figure = px.imshow([[0, 2], [2, 0]], x=["Joy", "Fear"], y=["Joy", "Fear"],
                           labels=dict(x="Codes", y="Codes", color="Count"))
        data, matrix = figure_tables(figure)
        self.assertEqual(["Codes", "Codes 2", "Count"], data[1])
        self.assertIn(["Joy", "Fear", 2], data[2])
        self.assertEqual(("Matrix", ["Codes", "Joy", "Fear"], [["Joy", 0, 2], ["Fear", 2, 0]]), matrix)

    def test_bubble_matrix_keeps_empty_cells_as_zero_in_the_matrix(self):
        data, matrix = figure_tables(sample_figures()["matrix"])
        self.assertEqual(3, len(data[2]))
        self.assertEqual([["Joy", 20, 12], ["Fear", 16, 0]], matrix[2])

    def test_hierarchy_and_sankey_keep_their_links(self):
        hierarchy = figure_tables(sample_figures()["sunburst"])[0]
        self.assertEqual(["Name", "Parent", "Value"], hierarchy[1])
        self.assertIn(["Joy", "Emotions", 5], hierarchy[2])
        sankey = figure_tables(sample_figures()["sankey"])[0]
        self.assertEqual([["Joy", "Case 1", 4], ["Joy", "Case 2", 1], ["Fear", "Case 1", 3]], sankey[2])

    def test_word_cloud_keeps_the_words_it_shows_with_their_counts(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".qualcoder").mkdir()
            (home / ".qualcoder" / "DroidSansMono.ttf").write_bytes(base64.decodebytes(DroidSansMono))
            picture = home / "cloud.png"
            with patch.dict(os.environ, {"HOME": temp, "USERPROFILE": temp}), \
                    patch("qualcoder.simple_wordcloud.webbrowser.open") as browser:
                cloud = Wordcloud(None, "", width=200, height=150, frequencies={"Fear": 2, "Joy": 5},
                                  save_filepath=str(picture), open_in_browser=False)
            self.assertEqual([("Joy", 5), ("Fear", 2)], cloud.shown_words)
            self.assertTrue(picture.exists())
            browser.assert_not_called()

    def test_grey_picture_is_drawn_in_greys(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "cloud.png"
            Image.new("L", (40, 30), 0).save(path)
            figure = image_figure(path)
        self.assertEqual("gray", figure.axes[0].images[0].get_cmap().name)
        self.assertEqual((0, 1), figure.axes[0].images[0].get_clim())


class TestChartNamesAndRelations(TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_export_names_tell_the_chart_and_its_data(self):
        expected = {("bar", "freq"): "Bar_chart_code_count", ("pie", "chars"): "Pie_chart_code_text_characters",
                    ("treemap", "area"): "Treemap_chart_code_image_area",
                    ("sunburst", "av"): "Sunburst_chart_code_av_segments",
                    ("stacked", "codes_by_cases"): "Stacked_bar_chart_codes_by_cases",
                    ("heatmap", "File"): "Heatmap_codes_by_file",
                    ("heatmap", "Cooccurrence"): "Heatmap_code_cooccurrence",
                    ("matrix", "mx_case_pct"): "Matrix_codes_by_case_percent",
                    ("sankey", "code_file"): "Sankey_chart_codes_by_file",
                    ("timeline", "events"): "Coding_history_events", ("attr_char", "Region"): "Bar_chart_attribute",
                    ("attr_num", "Age"): "Histogram_attribute"}
        for (chart, data), name in expected.items():
            self.assertEqual(name, ViewCharts._chart_export_name(chart, data))

    def test_data_export_writes_the_tables_and_the_description_of_the_chart(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "data.xlsx"
            app = SimpleNamespace(project_name="project.qda")
            tables = [("Data", ["Code", "Count"], [["Joy", 5], ["Bell\x07", 2]]),
                      ("Matrix", ["Codes", "File 1"], [["Joy", 5]])]
            info = [["Chart", "Bar - Code frequency"], ["Selection", "Coders: all"]]
            charts = SimpleNamespace(app=app, current_chart_name="Bar_chart_code_count", current_chart_info=info,
                                     _chart_data_tables=lambda: tables,
                                     _spreadsheet_value=ViewCharts._spreadsheet_value)
            with patch("qualcoder.view_charts.select_file_to_save", return_value=str(path)) as dialog, \
                    patch("qualcoder.view_charts.Message"):
                ViewCharts.export_excel(charts)
            self.assertEqual("Bar_chart_code_count.xlsx", dialog.call_args.args[1])
            workbook = openpyxl.load_workbook(path)
            self.assertEqual(["Data", "Matrix", "Info"], workbook.sheetnames)
            self.assertEqual([("Code", "Count"), ("Joy", 5), ("Bell", 2)], list(workbook["Data"].values))
            self.assertTrue(workbook["Data"]["A1"].font.bold)
            info = dict(workbook["Info"].values)
            self.assertEqual("Bar - Code frequency", info["Chart"])
            self.assertEqual("project.qda", info["Project"])
            self.assertIn("Exported", info)

    def test_matrix_relations_follow_the_code_relations_report(self):
        report = SimpleNamespace(_source_text=lambda fid, pos0, pos1: "",
                                 _add_relation_texts=lambda *args: None)
        positions = [(pos0, pos1) for pos0, pos1 in product(range(0, 7), repeat=2) if pos0 < pos1]
        for (pos0_a, pos1_a), (pos0_b, pos1_b) in product(positions, repeat=2):
            result = DialogReportRelations.relation(report, [1, 1, pos0_a, pos1_a], [1, 2, pos0_b, pos1_b])
            relation, distance = code_relation_type(pos0_a, pos1_a, pos0_b, pos1_b)
            self.assertEqual(result['relation'], relation, (pos0_a, pos1_a, pos0_b, pos1_b))
            if relation == "P":
                self.assertEqual(result['distance'], distance)

    def test_touching_segments_are_proximity_not_overlap(self):
        self.assertEqual(("P", 0), code_relation_type(0, 5, 5, 9))
        self.assertEqual(("E", 0), code_relation_type(2, 6, 2, 6))
        self.assertEqual(("I", 0), code_relation_type(2, 6, 3, 5))
        self.assertEqual(("O", 0), code_relation_type(2, 6, 4, 9))
        self.assertEqual(("P", 3), code_relation_type(8, 9, 2, 5))
