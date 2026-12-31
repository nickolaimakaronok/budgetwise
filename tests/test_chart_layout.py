"""
tests/test_chart_layout.py
The legend of the pie chart on Analytics fits into a narrow window.
Before, the chart was always 700 pixels wide and the window cut off its right side.
Run with: python -m pytest tests/test_chart_layout.py -v
"""

import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg

from ui.pages.analytics import _pie_figure


def _rows(names):
    return [{"category": type("C", (), {"name": n})(), "spent_cents": 1000 + i, "color": "#16A34A"}
            for i, n in enumerate(names)]


@pytest.mark.parametrize("width", [480, 560, 700, 1400])
@pytest.mark.parametrize("names", [
    ["Food", "Rent"],
    ["Lebensmittel und Haushalt", "Развлечения и подписки", "Transport"] * 4,
    ["A very long category name that somebody typed in without thinking about it"],
])
def test_legend_is_inside_the_chart(width, names):
    fig = _pie_figure(_rows(names))
    canvas = FigureCanvasAgg(fig)
    fig.set_size_inches(width / fig.dpi, fig.get_figheight())    # what the window does on resize
    canvas.draw()
    box = fig.legends[0].get_window_extent()
    pie = fig.axes[0].get_window_extent()
    assert box.x0 >= 0 and box.x1 <= width
    assert box.y0 >= 0 and box.y1 <= fig.bbox.height
    assert pie.width > 120                                       # the pie is still readable


def test_legend_text_can_be_drawn():
    """No squares for emoji, and Hebrew in the order it is drawn in (left to right)."""
    fig = _pie_figure(_rows(["🍕 Pizza", "אוכל"]))
    assert [text.get_text() for text in fig.legends[0].get_texts()] == ["Pizza", "אוכל"[::-1]]


def test_small_slices_have_no_percentage():
    """Next to each other they were printed on top of one another."""
    rows = _rows(["Rent", "Food", "Bus", "Tea", "Gum"])
    for row, cents in zip(rows, (7000, 2600, 200, 100, 100)):
        row["spent_cents"] = cents
    fig = _pie_figure(rows)
    assert [text.get_text() for text in fig.axes[0].texts if "%" in text.get_text()] == ["70%", "26%"]


def test_labels_of_the_smallest_shown_slices_do_not_overlap():
    rows = _rows([str(i) for i in range(20)])
    for row in rows:
        row["spent_cents"] = 500                                 # 5% each
    fig = _pie_figure(rows)
    FigureCanvasAgg(fig).draw()
    boxes = [text.get_window_extent() for text in fig.axes[0].texts if text.get_text() == "5%"]
    assert len(boxes) == 20
    assert not any(a.overlaps(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
