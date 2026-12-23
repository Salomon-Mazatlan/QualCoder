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
https://qualcoder.org/

Static drawing of the plotly figures of the Charts report with matplotlib, for the preview
inside QualCoder and the PNG export. The interactive figure stays with plotly, in the web browser.
Also the data behind a figure as tables, for the spreadsheet export.
"""

import html
import math
import re

from matplotlib import colors as mcolors
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch, Rectangle, Wedge
from matplotlib.path import Path as DrawingPath
import numpy as np
import pandas as pd

# Plotly default colour sequence, used when a trace does not set its colours
PLOTLY_COLOURS = ("#636efa", "#EF553B", "#00cc96", "#ab63fa", "#FFA15A", "#19d3f3", "#FF6692", "#B6E880",
                  "#FF97FF", "#FECB52")
NEUTRAL = "#BFBFBF"
OUTLINE = "#5a5a5a"
CLICK_MARGIN = 4  # Pixels around a bar that still count as the bar, so thin ones can be clicked
MAX_LABEL = 38
DEFAULT_FONT_SIZE = 8  # Points of the labels, the other texts keep their proportion to them
MAX_LEGEND = 28
MARKERS = {"diamond": "D", "circle": "o", "square": "s", "cross": "P", "x": "X", "triangle-up": "^"}


class ChartFigure(Figure):
    """Drawing of a chart that knows the names each of its marks stands for."""

    def __init__(self, *args, font_size=DEFAULT_FONT_SIZE, **kwargs):
        super().__init__(*args, **kwargs)
        self.font_scale = font_size / DEFAULT_FONT_SIZE
        self.chart_axes = None
        self.marks = []  # (x0, x1, y0, y1, path or None for a rectangle, names) in data coordinates
        self.cells = {}  # (row, column) to names, only cells with a value
        self.spokes = []  # Names around a radar chart
        self.points = []  # (collection, names of each point)

    def text_size(self, points):
        """Size of a text for the font chosen, from its size with the default one."""

        return points * self.font_scale

    def text_limit(self, characters):
        """Longest label allowed, shorter when the font is larger than the default."""

        return max(8, int(characters / max(self.font_scale, 1.0)))

    def add_mark(self, x0, x1, y0, y1, names, path=None):
        self.marks.append((x0, x1, y0, y1, path, names))

    def add_shape(self, path, names):
        """A mark with the outline of a path in data coordinates."""

        box = path.get_extents()
        self.add_mark(box.x0, box.x1, box.y0, box.y1, names, path)

    def names_at(self, event):
        """Names of the mark under a mouse event of the canvas.

        Returns:
            None outside the marks, otherwise
            (category, series) for a bar, (row, column) for a cell, (source, target) for a sankey link;
            the second name is empty when there is only one, and a sankey node leaves its other side empty;
            for points, a tuple with (category, series, key) of each point under the pointer
        """

        if self.chart_axes is None or event.inaxes is not self.chart_axes:
            return None
        if self.cells:
            return self.cells.get((round(event.ydata), round(event.xdata)))
        if self.spokes:
            return self.spokes[round(event.xdata / (2 * math.pi) * len(self.spokes)) % len(self.spokes)]
        if self.points:
            return tuple(names[index] for collection, names in self.points
                         for index in collection.contains(event)[1].get("ind", ())) or None
        return self._mark_names_at(event.xdata, event.ydata)

    def _mark_names_at(self, x, y):
        for x0, x1, y0, y1, path, names in reversed(self.marks):  # The last ones are drawn on top
            if x0 <= x <= x1 and y0 <= y <= y1 and (path is None or path.contains_point((x, y))):
                return names
        corners = self.chart_axes.transData.inverted().transform([(0, 0), (CLICK_MARGIN, CLICK_MARGIN)])
        margin_x, margin_y = (float(abs(size)) for size in corners[1] - corners[0])
        for x0, x1, y0, y1, path, names in self.marks:
            if path is None and x0 - margin_x <= x <= x1 + margin_x and y0 - margin_y <= y <= y1 + margin_y:
                return names
        return None


def matplotlib_figure(plotly_figure, width=9.0, height=6.0, font_size=DEFAULT_FONT_SIZE):
    """Draw a plotly figure of the Charts report as a matplotlib Figure.

    Args:
        plotly_figure: plotly.graph_objects.Figure with traces of one type
        width, height: size in inches
        font_size: points of the labels

    Returns:
        ChartFigure

    Raises:
        ValueError: the trace type has no static drawing
    """

    traces = list(plotly_figure.data)
    if not traces:
        raise ValueError("Figure without traces")
    drawers = {"bar": _draw_bars, "pie": _draw_pie, "histogram": _draw_histogram, "heatmap": _draw_heatmap,
               "scatter": _draw_scatter, "scatterpolar": _draw_radar, "sunburst": _draw_sunburst,
               "treemap": _draw_treemap, "icicle": _draw_icicle, "sankey": _draw_sankey}
    drawer = drawers.get(traces[0].type)
    if drawer is None:
        raise ValueError(f"No static drawing for {traces[0].type}")
    figure = ChartFigure(figsize=(width, height), dpi=100, layout="constrained", font_size=font_size)
    drawer(figure, plotly_figure, traces)
    title = _plain_text(plotly_figure.layout.title.text)
    if title:
        figure.suptitle(title, x=0.01, ha="left", fontsize=figure.text_size(10))
    return figure


def image_figure(image_path, width=9.0, height=6.0, word_boxes=()):
    """A picture, e.g. a word cloud, as a ChartFigure without axes.

    Args:
        image_path: file of the picture
        width, height: size in inches
        word_boxes: (word, x0, y0, x1, y1) in pixels of the picture, the marks that can be clicked
    """

    from matplotlib import image as mimage
    figure = ChartFigure(figsize=(width, height), dpi=100, layout="constrained")
    ax = figure.add_subplot()
    figure.chart_axes = ax
    # A small word can sit inside the box of a large one, so small boxes go on top
    for word, x0, y0, x1, y1 in sorted(word_boxes, key=lambda box: (box[1] - box[3]) * (box[4] - box[2])):
        figure.add_mark(x0, x1, y0, y1, (word, ""))
    # The grey map only applies to a picture without colour channels
    ax.imshow(mimage.imread(image_path), cmap="gray", vmin=0, vmax=1)
    ax.set_axis_off()
    return figure


def preferred_size(plotly_figure, font_size=DEFAULT_FONT_SIZE):
    """Smallest size in pixels that keeps the labels of a large chart readable.

    Args:
        plotly_figure: plotly.graph_objects.Figure
        font_size: points of the labels

    Returns:
        (width, height), each 0 when the chart can take any size
    """

    traces = list(plotly_figure.data)
    if not traces:
        return 0, 0
    scale = font_size / DEFAULT_FONT_SIZE

    def needed(pixels, count, margin):
        return int(pixels * scale * count + margin * max(scale, 1.0))

    trace = traces[0]
    if trace.type == "heatmap":
        rows, columns = np.shape(np.array(trace.z, dtype=float))
        return needed(34, columns, 320), needed(22, rows, 220)
    if trace.type == "scatter" and _is_sequence(trace.marker.size):
        return needed(40, len(set(_strings(trace.x))), 320), needed(24, len(set(_strings(trace.y))), 220)
    if trace.type == "scatter":
        return 0, needed(18, len({name for one in traces for name in _strings(one.y)}), 160)
    if trace.type == "bar":
        horizontal = trace.orientation == "h"
        categories = {name for one in traces for name in _strings(one.y if horizontal else one.x)}
        return (0, needed(18, len(categories), 160)) if horizontal else (needed(18, len(categories), 320), 0)
    if trace.type == "sankey":
        tallest_column = max(len(set(trace.link.source)), len(set(trace.link.target)))
        return 0, needed(14, tallest_column, 160)
    return 0, 0


# --- text and colour helpers ---

def _plain_text(text):
    """Plotly label without its small subset of html: line breaks kept, tags dropped."""

    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", str(text))
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _short(text, limit=MAX_LABEL):
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _is_sequence(value):
    return isinstance(value, (list, tuple, np.ndarray, pd.Series))


def _strings(values):
    return [] if values is None else [str(value) for value in values]


def _numbers(values):
    return [] if values is None else [0.0 if value is None else float(value) for value in values]


def _colour(value, default=NEUTRAL):
    """A plotly colour (hex, css name, rgb() or rgba()) as a matplotlib colour."""

    if value is None:
        return default
    text = str(value).strip()
    match = re.fullmatch(r"rgba?\(([^)]+)\)", text)
    if match:
        parts = [float(part) for part in match.group(1).split(",")]
        rgb = [min(max(part / 255.0, 0.0), 1.0) for part in parts[:3]]
        return (*rgb, parts[3]) if len(parts) > 3 else tuple(rgb)
    return text if mcolors.is_color_like(text) else default


def _contrast(colour):
    """Black or white, whichever reads better over the colour."""

    red, green, blue = mcolors.to_rgb(colour)
    return "#000000" if 0.299 * red + 0.587 * green + 0.114 * blue > 0.5 else "#FFFFFF"


def _colourway(plotly_figure):
    return list(plotly_figure.layout.colorway or PLOTLY_COLOURS)


def _trace_colours(trace, count, fallback):
    """One colour per mark of a trace: its own list, its single colour or the fallback."""

    colour = trace.marker.color if trace.marker is not None else None
    if _is_sequence(colour):
        return [_colour(one, fallback) for one in colour][:count] + [fallback] * max(0, count - len(colour))
    return [_colour(colour, fallback)] * count


def _outline(trace):
    line = trace.marker.line if trace.marker is not None else None
    if line is None or line.color is None or _is_sequence(line.color):
        return "none", 0.0
    return _colour(line.color, OUTLINE), float(line.width or 0.7)


def _ordered_unique(values):
    return list(dict.fromkeys(values))


def _axis_title(axis):
    return _plain_text(axis.title.text) if axis is not None and axis.title is not None else ""


def _swatches(axis):
    """Colour squares that the Charts report puts in front of code names on an axis.

    Returns:
        dict of {category: colour}
    """

    if axis is None or not axis.tickvals or not axis.ticktext:
        return {}
    found = {}
    for value, text in zip(axis.tickvals, axis.ticktext):
        match = re.search(r"color:\s*([^'\";>]+)", str(text))
        if match:
            found[str(value)] = _colour(match.group(1))
    return found


def _label_categories(ax, which, categories, swatches, top=False):
    """Category names on an axis, with the colour square of each code when it has one."""

    figure = ax.figure
    positions = range(len(categories))
    labels = [_short(name, figure.text_limit(MAX_LABEL)) for name in categories]
    if which == "y":
        ax.set_yticks(positions, labels, fontsize=figure.text_size(8))
    else:
        rotation = 45 if max((len(label) for label in labels), default=0) > 4 else 0
        ax.set_xticks(positions, labels, fontsize=figure.text_size(8), rotation=rotation,
                      ha=("left" if top else "right") if rotation else "center", rotation_mode="anchor")
    if not swatches:
        return
    colours = [swatches.get(name, "none") for name in categories]
    ax.tick_params(axis=which, pad=13)
    if which == "y":
        ax.scatter([-0.012] * len(categories), positions, marker="s", s=42, c=colours, edgecolors=OUTLINE,
                   linewidths=0.5, transform=ax.get_yaxis_transform(), clip_on=False, zorder=5)
    else:
        ax.scatter(positions, [1.012 if top else -0.012] * len(categories), marker="s", s=42, c=colours,
                   edgecolors=OUTLINE, linewidths=0.5, transform=ax.get_xaxis_transform(), clip_on=False, zorder=5)


def _legend(ax, title="", outside=True):
    figure = ax.figure
    handles, labels = ax.get_legend_handles_labels()
    if not handles:
        return
    if len(handles) > MAX_LEGEND:
        handles, labels = handles[:MAX_LEGEND], labels[:MAX_LEGEND - 1] + ["…"]
    labels = [_short(label, figure.text_limit(30)) for label in labels]
    place = dict(loc="upper left", bbox_to_anchor=(1.01, 1.0)) if outside else dict(loc="best")
    ax.legend(handles, labels, title=_plain_text(title) or None, fontsize=figure.text_size(8),
              title_fontsize=figure.text_size(8), frameon=False, **place)


# --- cartesian charts ---

def _draw_bars(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    layout = plotly_figure.layout
    horizontal = traces[0].orientation == "h"
    category_axis, value_axis = (layout.yaxis, layout.xaxis) if horizontal else (layout.xaxis, layout.yaxis)
    categories = _ordered_unique(name for trace in traces for name in _strings(trace.y if horizontal else trace.x))
    position = {name: index for index, name in enumerate(categories)}
    grouped = layout.barmode == "group"
    thickness = 0.8 / len(traces) if grouped else 0.8
    reached = [0.0] * len(categories)
    colourway = _colourway(plotly_figure)
    for number, trace in enumerate(traces):
        names = _strings(trace.y if horizontal else trace.x)
        values = _numbers(trace.x if horizontal else trace.y)
        colours = _trace_colours(trace, len(names), colourway[number % len(colourway)])
        edge, edge_width = _outline(trace)
        places, starts = [], []
        for name, value in zip(names, values):
            index = position[name]
            if grouped:
                places.append(index - 0.4 + thickness * (number + 0.5))
                starts.append(0.0)
            else:
                places.append(index)
                starts.append(reached[index])
                reached[index] += value
        draw = ax.barh if horizontal else ax.bar
        extent = {"height": thickness, "left": starts} if horizontal else {"width": thickness, "bottom": starts}
        draw(places, values, color=colours, edgecolor=edge, linewidth=edge_width, label=trace.name or None, **extent)
        for name, place, start, value in zip(names, places, starts, values):
            along, across = (start, start + value), (place - thickness / 2, place + thickness / 2)
            figure.add_mark(*(along + across if horizontal else across + along), (name, trace.name or ""))
    _label_categories(ax, "y" if horizontal else "x", categories, _swatches(category_axis))
    if horizontal:
        ax.set_xlabel(_axis_title(value_axis), fontsize=figure.text_size(9))
        ax.set_ylabel(_axis_title(category_axis), fontsize=figure.text_size(9))
        ax.set_ylim(-0.6, len(categories) - 0.4)
    else:
        ax.set_ylabel(_axis_title(value_axis), fontsize=figure.text_size(9))
        ax.set_xlabel(_axis_title(category_axis), fontsize=figure.text_size(9))
        ax.set_xlim(-0.6, len(categories) - 0.4)
    ax.tick_params(labelsize=figure.text_size(8))
    ax.spines[["top", "right"]].set_visible(False)
    if len(traces) > 1 and layout.showlegend is not False:
        _legend(ax, layout.legend.title.text if layout.legend.title is not None else "")


def _draw_histogram(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    values = [float(value) for value in traces[0].x if value is not None and not pd.isna(value)]
    colour = _trace_colours(traces[0], 1, _colourway(plotly_figure)[0])[0]
    counts, edges, _bars = ax.hist(values, bins=min(30, max(5, int(math.sqrt(len(values))) + 1)), color=colour,
                                   edgecolor="white")
    edges = [float(edge) for edge in edges]
    for index, (count, low, high) in enumerate(zip(counts, edges, edges[1:])):
        if count:
            # Only the last bin includes its upper edge
            names = (f"{low:g} - {high:g}", (low, high, index == len(counts) - 1))
            figure.add_mark(low, high, 0.0, float(count), names)
    ax.set_xlabel(_axis_title(plotly_figure.layout.xaxis), fontsize=figure.text_size(9))
    ax.set_ylabel(_axis_title(plotly_figure.layout.yaxis) or "count", fontsize=figure.text_size(9))
    ax.tick_params(labelsize=figure.text_size(8))
    ax.spines[["top", "right"]].set_visible(False)


def _colour_map(plotly_figure, trace):
    """Colour scale of a heatmap as a matplotlib colour map."""

    scale = trace.colorscale
    if scale is None and plotly_figure.layout.coloraxis is not None:
        scale = plotly_figure.layout.coloraxis.colorscale
    if scale is None:
        return "plasma"
    if isinstance(scale, str):
        return "Greys" if scale.lower() in ("greys", "gray", "grey") else "plasma"
    stops = [(float(place), _colour(colour)) for place, colour in scale]
    return mcolors.LinearSegmentedColormap.from_list("plotly_scale", stops)


def _draw_heatmap(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    trace = traces[0]
    layout = plotly_figure.layout
    values = np.array(trace.z, dtype=float)
    columns = _strings(trace.x) or [str(index) for index in range(values.shape[1])]
    rows = _strings(trace.y) or [str(index) for index in range(values.shape[0])]
    image = ax.imshow(values, aspect="auto", cmap=_colour_map(plotly_figure, trace))
    figure.cells = {(row, column): (rows[row], columns[column]) for row, column in np.argwhere(values > 0).tolist()}
    top = layout.xaxis.side == "top"
    if top:
        ax.xaxis.tick_top()
        ax.xaxis.set_label_position("top")
    _label_categories(ax, "x", columns, _swatches(layout.xaxis), top=top)
    _label_categories(ax, "y", rows, _swatches(layout.yaxis))
    ax.set_xlabel(_axis_title(layout.xaxis), fontsize=figure.text_size(9))
    ax.set_ylabel(_axis_title(layout.yaxis), fontsize=figure.text_size(9))
    if values.size <= 900:
        # No hover in a static picture, so each cell shows its value
        limit = np.nanmax(values) if values.size else 0
        for row in range(values.shape[0]):
            for column in range(values.shape[1]):
                value = values[row, column]
                if value:
                    shade = image.cmap(image.norm(value))
                    ax.text(column, row, f"{value:g}", ha="center", va="center", fontsize=figure.text_size(7),
                            color=_contrast(shade) if limit else "#000000")
    scale_title = ""
    if layout.coloraxis is not None and layout.coloraxis.colorbar is not None \
            and layout.coloraxis.colorbar.title is not None:
        scale_title = _plain_text(layout.coloraxis.colorbar.title.text)
    bar = figure.colorbar(image, ax=ax, shrink=0.8)
    bar.set_label(scale_title, fontsize=figure.text_size(8))
    bar.ax.tick_params(labelsize=figure.text_size(7))


def _axis_categories(axis, found):
    """Categories of an axis in plotly order: its fixed array first, then as they appear."""

    fixed = _strings(axis.categoryarray) if axis is not None and axis.categoryarray is not None else []
    return _ordered_unique(fixed + found)


def _draw_scatter(figure, plotly_figure, traces):
    if _is_sequence(traces[0].marker.size):
        _draw_bubble_matrix(figure, plotly_figure, traces[0])
    else:
        _draw_points(figure, plotly_figure, traces)


def _draw_bubble_matrix(figure, plotly_figure, trace):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    layout = plotly_figure.layout
    columns = _axis_categories(layout.xaxis, _strings(trace.x))
    rows = _axis_categories(layout.yaxis, _strings(trace.y))
    column_of = {name: index for index, name in enumerate(columns)}
    row_of = {name: index for index, name in enumerate(rows)}
    sizes = _numbers(trace.marker.size)
    largest = max(sizes) if sizes else 1.0
    # Area follows the value; the largest bubble nearly fills its cell
    width, height = figure.get_size_inches()
    cell = 72.0 * min(width * 0.7 / max(len(columns), 1), height * 0.7 / max(len(rows), 1))
    widest = min(max(cell * 0.85, 10.0), 46.0)
    areas = [max(value / largest * widest ** 2, 36.0) for value in sizes]
    edge, edge_width = _outline(trace)
    xs = [column_of[name] for name in _strings(trace.x)]
    ys = [row_of[name] for name in _strings(trace.y)]
    figure.cells = {(y, x): (rows[y], columns[x]) for x, y in zip(xs, ys)}
    colours = _trace_colours(trace, len(sizes), NEUTRAL)
    ax.scatter(xs, ys, s=areas, c=colours, edgecolors=edge, linewidths=edge_width, zorder=3)
    if trace.text is not None and len(sizes) <= 400:
        for x, y, text, area in zip(xs, ys, _strings(trace.text), areas):
            if area >= 200 * figure.font_scale ** 2:
                ax.text(x, y, text, ha="center", va="center", fontsize=figure.text_size(7),
                        color="#111111", zorder=4)
    top = layout.xaxis.side == "top"
    if top:
        ax.xaxis.tick_top()
        ax.xaxis.set_label_position("top")
    _label_categories(ax, "x", columns, _swatches(layout.xaxis), top=top)
    _label_categories(ax, "y", rows, _swatches(layout.yaxis))
    ax.set_xlim(-0.6, len(columns) - 0.4)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xlabel(_axis_title(layout.xaxis), fontsize=figure.text_size(9))
    ax.set_ylabel(_axis_title(layout.yaxis), fontsize=figure.text_size(9))
    ax.grid(color="#e6e6e6", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ax.spines.values():
        side.set_color("#cccccc")


def _dates(values):
    """Values of a date axis as a pandas Series of datetimes, None when they are numbers or not dates."""

    values = list(values)
    if all(isinstance(value, (int, float, np.number)) for value in values):
        return None
    try:
        dates = pd.to_datetime(pd.Series(values), errors="coerce", format="mixed")
    except (TypeError, ValueError):
        dates = pd.to_datetime(pd.Series(values), errors="coerce")
    return None if dates.isna().all() else dates


def _draw_points(figure, plotly_figure, traces):
    """Markers over a date or number axis with categories on the other, e.g. the coding history.
    The last item of the custom data of a point is its key."""

    ax = figure.add_subplot()
    figure.chart_axes = ax
    layout = plotly_figure.layout
    rows = _axis_categories(layout.yaxis, [name for trace in traces for name in _strings(trace.y)])
    row_of = {name: index for index, name in enumerate(rows)}
    for trace in traces:
        ys = [row_of[name] for name in _strings(trace.y)]
        colours = _trace_colours(trace, len(ys), NEUTRAL)
        keys = [""] * len(ys) if trace.customdata is None else [str(one[-1]) for one in trace.customdata]
        names = [(name, trace.name or "", key) for name, key in zip(_strings(trace.y), keys)]
        dates = _dates(trace.x)
        if dates is None:
            xs = _numbers(trace.x)
        else:
            # Points without a readable date are left out
            keep = [not missing for missing in dates.isna()]
            xs = [date for date, kept in zip(dates.dt.to_pydatetime(), keep) if kept]
            ys = [y for y, kept in zip(ys, keep) if kept]
            colours = [colour for colour, kept in zip(colours, keep) if kept]
            names = [name for name, kept in zip(names, keep) if kept]
        size = float(trace.marker.size or 8)
        edge, edge_width = _outline(trace)
        collection = ax.scatter(xs, ys, s=(size * 0.8) ** 2, c=colours,
                                marker=MARKERS.get(str(trace.marker.symbol), "o"), edgecolors=edge,
                                linewidths=edge_width, label=trace.name or None, zorder=3)
        figure.points.append((collection, names))
    _label_categories(ax, "y", rows, _swatches(layout.yaxis))
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xlabel(_axis_title(layout.xaxis), fontsize=figure.text_size(9))
    ax.set_ylabel(_axis_title(layout.yaxis), fontsize=figure.text_size(9))
    ax.tick_params(axis="x", labelsize=figure.text_size(8), rotation=30)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    if len(traces) > 1 or traces[0].name:
        legend = layout.legend.title.text if layout.legend.title is not None else ""
        _legend(ax, legend)
        for handle in ax.get_legend().legend_handles:
            handle.set_facecolor(NEUTRAL)


# --- pie and radar ---

def _draw_pie(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    trace = traces[0]
    names = _strings(trace.labels)
    values = _numbers(trace.values)
    colourway = _colourway(plotly_figure)
    own = trace.marker.colors if trace.marker is not None else None
    colours = [_colour(own[index]) if own is not None and index < len(own) else colourway[index % len(colourway)]
               for index in range(len(names))]
    slices = sorted(zip(values, names, colours), key=lambda one: -one[0])
    total = sum(values) or 1.0
    edge, edge_width = _outline(trace)
    wedges, _texts, percents = ax.pie(
        [one[0] for one in slices], colors=[one[2] for one in slices], startangle=90, counterclock=False,
        autopct=lambda share: f"{share:.1f}%" if share >= 3 else "", pctdistance=0.72,
        wedgeprops={"edgecolor": edge if edge != "none" else "white", "linewidth": edge_width or 0.7},
        textprops={"fontsize": figure.text_size(8)})
    for wedge, one in zip(wedges, slices):
        if one[0] > 0:
            figure.add_shape(wedge.get_path(), (one[1], ""))
    for wedge, percent in zip(wedges, percents):
        percent.set_color(_contrast(wedge.get_facecolor()))
    shown = slices[:MAX_LEGEND]
    labels = [f"{_short(name, figure.text_limit(30))} ({value:g}, {100 * value / total:.1f}%)"
              for value, name, _colour_ in shown]
    if len(slices) > MAX_LEGEND:
        labels[-1] = "…"
    ax.legend(wedges[:len(shown)], labels, loc="center left", bbox_to_anchor=(1.0, 0.5),
              fontsize=figure.text_size(8), frameon=False)
    ax.set_aspect("equal")


def _draw_radar(figure, plotly_figure, traces):
    ax = figure.add_subplot(projection="polar")
    figure.chart_axes = ax
    trace = traces[0]
    names = _strings(trace.theta)
    values = _numbers(trace.r)
    if len(names) > 1 and names[0] == names[-1]:
        names, values = names[:-1], values[:-1]
    figure.spokes = [(name, "") for name in names]
    angles = [2 * math.pi * index / max(len(names), 1) for index in range(len(names))]
    line_colour = _colour(trace.line.color if trace.line is not None else None, "#7f8fa6")
    ax.set_theta_offset(math.pi / 2)
    ax.set_theta_direction(-1)
    ax.plot(angles + angles[:1], values + values[:1], color=line_colour, linewidth=1.2)
    ax.fill(angles + angles[:1], values + values[:1], color=line_colour, alpha=0.25)
    ax.scatter(angles, values, s=46, c=_trace_colours(trace, len(names), NEUTRAL), edgecolors=OUTLINE,
               linewidths=0.7, zorder=3)
    ax.set_xticks(angles, [_short(name, figure.text_limit(24)) for name in names], fontsize=figure.text_size(8))
    for label, angle in zip(ax.get_xticklabels(), angles):
        # Names at the sides start or end at the circle, so they do not cross it
        side = math.sin(angle)
        label.set_horizontalalignment("center" if abs(side) < 0.1 else "left" if side > 0 else "right")
    ax.tick_params(axis="y", labelsize=figure.text_size(7))
    ax.set_ylim(0, max(values, default=1) * 1.08 or 1)


# --- hierarchies ---

def _hierarchy(trace):
    """Tree of a sunburst, treemap or icicle trace.

    Returns:
        list of root nodes; a node is a dict with label, value, colour, text colour and children,
        the value of a node includes its children
    """

    labels = _strings(trace.labels)
    parents = _strings(trace.parents) if trace.parents is not None else [""] * len(labels)
    values = _numbers(trace.values) if trace.values is not None else [1.0] * len(labels)
    colours = list(trace.marker.colors) if trace.marker is not None and trace.marker.colors is not None else []
    text_colours = trace.insidetextfont.color if trace.insidetextfont is not None else None
    nodes = {}
    for index, label in enumerate(labels):
        colour = _colour(colours[index]) if index < len(colours) else NEUTRAL
        text = _colour(text_colours[index], _contrast(colour)) \
            if _is_sequence(text_colours) and index < len(text_colours) else _contrast(colour)
        nodes[label] = {"label": label, "value": values[index], "colour": colour, "text": text, "children": []}
    roots = []
    for label, parent in zip(labels, parents):
        if parent and parent in nodes and parent != label:
            nodes[parent]["children"].append(nodes[label])
        else:
            roots.append(nodes[label])
    if trace.branchvalues != "total":
        def add_children(node):
            node["value"] += sum(add_children(child) for child in node["children"])
            return node["value"]
        for root in roots:
            add_children(root)
    for node in nodes.values():
        node["children"].sort(key=lambda child: -child["value"])
    roots.sort(key=lambda node: -node["value"])
    return roots


def _depth(nodes):
    return 1 + max((_depth(node["children"]) for node in nodes), default=0) if nodes else 0


def _draw_sunburst(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    roots = _hierarchy(traces[0])
    levels = _depth(roots)
    hole = 0.12
    ring = (1.0 - hole) / max(levels, 1)

    def draw(nodes, start, span, level, whole):
        angle = start
        for node in nodes:
            share = span * node["value"] / whole if whole else 0.0
            if share <= 0:
                continue
            inner = hole + ring * level
            # Clockwise from twelve o'clock
            wedge = ax.add_patch(Wedge((0, 0), inner + ring, 90 - angle - share, 90 - angle, width=ring,
                                       facecolor=node["colour"], edgecolor="white", linewidth=0.8))
            figure.add_shape(wedge.get_path(), (node["label"], ""))
            middle = math.radians(90 - angle - share / 2)
            radius = inner + ring / 2
            if math.radians(share) * radius > figure.text_size(0.07):
                turn = math.degrees(middle)
                turn = turn + 180 if math.cos(middle) < 0 else turn
                ax.text(radius * math.cos(middle), radius * math.sin(middle),
                        _short(node["label"], figure.text_limit(16)), ha="center", va="center",
                        fontsize=figure.text_size(7), color=node["text"], rotation=turn, rotation_mode="anchor")
            draw(node["children"], angle, share, level + 1, node["value"])
            angle += share

    draw(roots, 0.0, 360.0, 0, sum(node["value"] for node in roots))
    ax.set_xlim(-1.02, 1.02)
    ax.set_ylim(-1.02, 1.02)
    ax.set_aspect("equal")
    ax.set_axis_off()


def _draw_icicle(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    roots = _hierarchy(traces[0])
    levels = max(_depth(roots), 1)

    def draw(nodes, top, height, level, whole):
        y = top
        for node in nodes:
            share = height * node["value"] / whole if whole else 0.0
            if share <= 0:
                continue
            ax.add_patch(Rectangle((level, y - share), 1, share, facecolor=node["colour"], edgecolor="white",
                                   linewidth=0.8))
            figure.add_mark(level, level + 1, y - share, y, (node["label"], ""))
            if share > figure.text_size(0.028):
                ax.text(level + 0.03, y - share / 2,
                        _short(f"{node['label']} ({node['value']:g})", figure.text_limit(30)), ha="left", va="center",
                        fontsize=figure.text_size(7), color=node["text"], clip_on=True)
            draw(node["children"], y, share, level + 1, node["value"])
            y -= share

    draw(roots, 1.0, 1.0, 0, sum(node["value"] for node in roots))
    ax.set_xlim(0, levels)
    ax.set_ylim(0, 1)
    ax.set_axis_off()


def _squarify(values, x, y, width, height):
    """Squarified treemap layout.

    Args:
        values: areas in descending order, their sum is the area of the rectangle

    Returns:
        list of (x, y, width, height), one per value
    """

    placed = []
    values = list(values)
    while values:
        short_side = min(width, height)
        row = [values.pop(0)]

        def worst(candidate):
            total = sum(candidate)
            return max(max(short_side ** 2 * value / total ** 2, total ** 2 / (short_side ** 2 * value))
                       for value in candidate) if total and short_side else float("inf")

        while values and worst(row + [values[0]]) <= worst(row):
            row.append(values.pop(0))
        total = sum(row)
        if width >= height:
            strip = total / height if height else 0.0
            offset = y
            for value in row:
                placed.append((x, offset, strip, value / strip if strip else 0.0))
                offset += value / strip if strip else 0.0
            x, width = x + strip, width - strip
        else:
            strip = total / width if width else 0.0
            offset = x
            for value in row:
                placed.append((offset, y, value / strip if strip else 0.0, strip))
                offset += value / strip if strip else 0.0
            y, height = y + strip, height - strip
    return placed


def _draw_treemap(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    roots = _hierarchy(traces[0])
    plot_width, plot_height = figure.get_size_inches()
    plot_width, plot_height = plot_width * 100, plot_height * 100 * 0.9
    header = figure.text_size(17.0)

    def draw(nodes, x, y, width, height, whole):
        live = [node for node in nodes if node["value"] > 0]
        if not live or width <= 2 or height <= 2 or not whole:
            return
        # Children take the share of the parent they add up to, the rest shows the parent itself
        used = min(sum(node["value"] for node in live) / whole, 1.0)
        height_used = height * used
        scale = width * height_used / sum(node["value"] for node in live)
        boxes = _squarify([node["value"] * scale for node in live], x, y + height - height_used, width, height_used)
        for node, (left, bottom, box_width, box_height) in zip(live, boxes):
            ax.add_patch(Rectangle((left, bottom), box_width, box_height, facecolor=node["colour"],
                                   edgecolor="white", linewidth=1.0))
            figure.add_mark(left, left + box_width, bottom, bottom + box_height, (node["label"], ""))
            if box_width > figure.text_size(34) and box_height > figure.text_size(12):
                ax.text(left + 4, bottom + box_height - 4, _short(f"{node['label']} ({node['value']:g})",
                                                                  max(int(box_width / figure.text_size(6)), 4)),
                        ha="left", va="top", fontsize=figure.text_size(7), color=node["text"], clip_on=True)
            if node["children"] and box_height > header + 6:
                draw(node["children"], left + 2, bottom + 2, box_width - 4, box_height - header - 2, node["value"])

    draw(roots, 0.0, 0.0, plot_width, plot_height, sum(node["value"] for node in roots))
    ax.set_xlim(0, plot_width)
    ax.set_ylim(0, plot_height)
    ax.set_axis_off()


# --- sankey ---

def _sankey_layers(count, links):
    """Column of each node: the longest path that reaches it."""

    layer = [0] * count
    for _round in range(count):
        moved = False
        for source, target, _value in links:
            if layer[target] < layer[source] + 1 <= count:
                layer[target] = layer[source] + 1
                moved = True
        if not moved:
            break
    return layer


def _draw_sankey(figure, plotly_figure, traces):
    ax = figure.add_subplot()
    figure.chart_axes = ax
    trace = traces[0]
    labels = _strings(trace.node.label)
    node_colours = list(trace.node.color) if _is_sequence(trace.node.color) else []
    colours = [_colour(node_colours[index]) if index < len(node_colours) else NEUTRAL for index in range(len(labels))]
    links = [(int(source), int(target), float(value)) for source, target, value
             in zip(trace.link.source, trace.link.target, trace.link.value) if value and source != target]
    count = len(labels)
    inflow, outflow = [0.0] * count, [0.0] * count
    for source, target, value in links:
        outflow[source] += value
        inflow[target] += value
    size = [max(inflow[index], outflow[index]) for index in range(count)]
    layer = _sankey_layers(count, links)
    columns = max(layer, default=0) + 1
    members = [[index for index in range(count) if layer[index] == column and size[index] > 0]
               for column in range(columns)]
    # Gaps between nodes take a third of the height at most
    gap = min(0.02, 0.33 / max(max(len(column) for column in members) - 1, 1))
    unit = min((1.0 - gap * (len(column) - 1)) / sum(size[index] for index in column)
               for column in members if column)
    node_width = 0.035
    left_of = [column * (1.0 - node_width) / max(columns - 1, 1) for column in range(columns)]
    top = {}
    for column, nodes in enumerate(members):
        if column:
            # Fewer crossings: nodes follow the average height of what flows into them
            centre = {}
            for index in nodes:
                feeding = [(top[source] - size[source] * unit / 2, value) for source, target, value in links
                           if target == index and source in top]
                weight = sum(value for _place, value in feeding)
                centre[index] = sum(place * value for place, value in feeding) / weight if weight else 0.5
            nodes.sort(key=lambda index: -centre[index])
        height = sum(size[index] for index in nodes) * unit + gap * (len(nodes) - 1)
        y = 0.5 + height / 2
        for index in nodes:
            top[index] = y
            y -= size[index] * unit + gap
    out_used, in_used = dict.fromkeys(top, 0.0), dict.fromkeys(top, 0.0)
    for source, target, value in sorted(links, key=lambda link: (-top.get(link[1], 0), -top.get(link[0], 0))):
        if source not in top or target not in top:
            continue
        band = value * unit
        x0 = left_of[layer[source]] + node_width
        x1 = left_of[layer[target]]
        y0 = top[source] - out_used[source]
        y1 = top[target] - in_used[target]
        out_used[source] += band
        in_used[target] += band
        bend = (x0 + x1) / 2
        outline = [(x0, y0), (bend, y0), (bend, y1), (x1, y1), (x1, y1 - band), (bend, y1 - band), (bend, y0 - band),
                   (x0, y0 - band), (x0, y0)]
        codes = [DrawingPath.MOVETO] + [DrawingPath.CURVE4] * 3 + [DrawingPath.LINETO] + [DrawingPath.CURVE4] * 3 \
            + [DrawingPath.CLOSEPOLY]
        band_path = DrawingPath(outline, codes)
        ax.add_patch(PathPatch(band_path, facecolor=colours[source], alpha=0.4, edgecolor="none"))
        figure.add_shape(band_path, (labels[source], labels[target]))
    for index, y in top.items():
        x = left_of[layer[index]]
        ax.add_patch(Rectangle((x, y - size[index] * unit), node_width, size[index] * unit, facecolor=colours[index],
                               edgecolor=OUTLINE, linewidth=0.6))
        figure.add_mark(x, x + node_width, y - size[index] * unit, y,
                        (labels[index], "") if outflow[index] else ("", labels[index]))
        last = layer[index] == columns - 1 and columns > 1
        ax.text(x - 0.008 if last else x + node_width + 0.008, y - size[index] * unit / 2,
                f"{_short(labels[index], figure.text_limit(30))} ({size[index]:g})",
                ha="right" if last else "left", va="center", fontsize=figure.text_size(7))
    ax.set_xlim(-0.01, 1.01)
    ax.set_ylim(-0.02, 1.02)
    ax.set_axis_off()


# --- data of a figure as tables ---

def figure_tables(plotly_figure):
    """Data behind a figure of the Charts report, as tables for a spreadsheet.

    Returns:
        list of (sheet name, headers, rows). "Data" has one row per value. Charts that cross two sets of names,
        e.g. codes by files, add "Matrix" with one set in rows and the other in columns. Empty when the
        figure has no table here, e.g. the coding history.
    """

    traces = list(plotly_figure.data)
    if not traces:
        return []
    readers = {"bar": _bar_tables, "pie": _pie_tables, "histogram": _histogram_tables, "heatmap": _heatmap_tables,
               "scatter": _bubble_tables, "scatterpolar": _radar_tables, "sunburst": _hierarchy_tables,
               "treemap": _hierarchy_tables, "icicle": _hierarchy_tables, "sankey": _sankey_tables}
    reader = readers.get(traces[0].type)
    return reader(plotly_figure, traces) if reader is not None else []


def _whole(value):
    """A number without decimals as an integer and the others with two decimals, for clean cells."""

    value = float(value)
    return int(value) if value.is_integer() else round(value, 2)


def _unique_headers(headers):
    """Headers with a number added to a repeated name, e.g. Codes and Codes 2."""

    counts = {}
    unique = []
    for header in headers:
        counts[header] = counts.get(header, 0) + 1
        unique.append(header if counts[header] == 1 else f"{header} {counts[header]}")
    return unique


def _own_colours(colours, count):
    """Colours of the marks as text, or None when the trace does not give one to each mark."""

    if not _is_sequence(colours) or len(colours) < count:
        return None
    return [str(colour) for colour in colours][:count]


def _named_values_table(name_header, value_header, names, values, colours):
    headers = [name_header, value_header]
    rows = [[name, _whole(value)] for name, value in zip(names, values)]
    if colours is not None:
        headers.append(_("Colour"))
        for row, colour in zip(rows, colours):
            row.append(colour)
    return ("Data", headers, rows)


def _crossed_tables(row_header, column_header, value_header, row_names, column_names, values):
    """Long and wide tables of values keyed by (row name, column name)."""

    long_rows = [[row, column, _whole(values[(row, column)])] for row in row_names for column in column_names
                 if (row, column) in values]
    wide_rows = [[row] + [_whole(values.get((row, column), 0)) for column in column_names] for row in row_names]
    return [("Data", _unique_headers([row_header, column_header, value_header]), long_rows),
            ("Matrix", [row_header] + list(column_names), wide_rows)]


def _bar_tables(plotly_figure, traces):
    layout = plotly_figure.layout
    horizontal = traces[0].orientation == "h"
    name_header = _axis_title(layout.yaxis if horizontal else layout.xaxis) or _("Name")
    value_header = _axis_title(layout.xaxis if horizontal else layout.yaxis) or _("Value")
    if len(traces) == 1 and not traces[0].name:
        trace = traces[0]
        names = _strings(trace.y if horizontal else trace.x)
        return [_named_values_table(name_header, value_header, names, _numbers(trace.x if horizontal else trace.y),
                                    _own_colours(trace.marker.color, len(names)))]
    # Stacked bars: the bars are the rows, the stacked series are the columns
    values = {}
    bars = []
    for trace in traces:
        names = _strings(trace.y if horizontal else trace.x)
        bars += names
        for name, value in zip(names, _numbers(trace.x if horizontal else trace.y)):
            values[(name, str(trace.name))] = values.get((name, str(trace.name)), 0) + value
    series_header = _plain_text(layout.legend.title.text) or _("Series")
    return _crossed_tables(name_header, series_header, value_header, _ordered_unique(bars),
                           _ordered_unique(str(trace.name) for trace in traces), values)


def _pie_tables(plotly_figure, traces):
    trace = traces[0]
    names = _strings(trace.labels)
    values = _numbers(trace.values)
    table = _named_values_table(_("Code"), _("Value"), names, values, _own_colours(trace.marker.colors, len(names)))
    total = sum(values)
    table[1].insert(2, _("Percent"))
    for row, value in zip(table[2], values):
        row.insert(2, round(100 * value / total, 2) if total else 0)
    return [table]


def _histogram_tables(plotly_figure, traces):
    header = _axis_title(plotly_figure.layout.xaxis) or _("Value")
    return [("Data", [header], [[_whole(value)] for value in _numbers(traces[0].x)])]


def _heatmap_tables(plotly_figure, traces):
    trace = traces[0]
    layout = plotly_figure.layout
    rows, columns = _strings(trace.y), _strings(trace.x)
    cells = np.array(trace.z, dtype=float)
    values = {(row, column): cells[i][j] for i, row in enumerate(rows) for j, column in enumerate(columns)}
    colour_bar = layout.coloraxis.colorbar.title.text if layout.coloraxis is not None else None
    return _crossed_tables(_axis_title(layout.yaxis) or _("Code"), _axis_title(layout.xaxis) or _("Name"),
                           _plain_text(colour_bar) or _("Count"), rows, columns, values)


def _bubble_tables(plotly_figure, traces):
    trace = traces[0]
    if not _is_sequence(trace.marker.size):
        return []
    layout = plotly_figure.layout
    rows, columns = _strings(trace.y), _strings(trace.x)
    values = dict(zip(zip(rows, columns), _numbers(trace.marker.size)))
    texts = _strings(trace.customdata) if trace.customdata is not None else []
    value_header = _("Percent") if texts and texts[0].endswith("%") else _("Count")
    return _crossed_tables(_axis_title(layout.yaxis) or _("Code"), _axis_title(layout.xaxis) or _("Name"),
                           value_header, _ordered_unique(rows), _axis_categories(layout.xaxis, columns), values)


def _radar_tables(plotly_figure, traces):
    trace = traces[0]
    names, values = _strings(trace.theta), _numbers(trace.r)
    if len(names) > 1 and names[0] == names[-1]:
        # The last point repeats the first one to close the outline
        names, values = names[:-1], values[:-1]
    return [_named_values_table(_("Code"), _plain_text(trace.name) or _("Count"), names, values,
                                _own_colours(trace.marker.color, len(names)))]


def _hierarchy_tables(plotly_figure, traces):
    trace = traces[0]
    names = _strings(trace.labels)
    table = _named_values_table(_("Name"), _("Value"), names, _numbers(trace.values),
                                _own_colours(trace.marker.colors, len(names)))
    table[1].insert(1, _("Parent"))
    for row, parent in zip(table[2], _strings(trace.parents)):
        row.insert(1, parent)
    return [table]


def _sankey_tables(plotly_figure, traces):
    trace = traces[0]
    labels = _strings(trace.node.label)
    rows = [[labels[int(source)], labels[int(target)], _whole(value)] for source, target, value
            in zip(trace.link.source, trace.link.target, trace.link.value)]
    return [("Data", [_("Source"), _("Target"), _("Value")], rows)]
