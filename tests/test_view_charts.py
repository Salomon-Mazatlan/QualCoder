"""Tests for the Charts report: static drawing of the preview, export names and the relation rules of the matrix."""

import builtins
from itertools import product
import os
from types import SimpleNamespace
from unittest import TestCase

builtins._ = getattr(builtins, '_', lambda value: value)

from matplotlib.figure import Figure
import plotly.express as px
import plotly.graph_objects as go
from PyQt6 import QtWidgets

from qualcoder.chart_preview import matplotlib_figure, preferred_size
from qualcoder.report_relations import code_relation_type, DialogReportRelations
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
