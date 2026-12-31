"""
utils/draw_text.py
Text typed by the user, made ready for the PDF report and the charts.
Unlike the app's windows, ReportLab and matplotlib draw letters one by one from
left to right with a single font: no emoji, and Hebrew has to be reordered first.
"""

import os
import unicodedata

import matplotlib
from bidi import get_display
from matplotlib.font_manager import get_font

# DejaVu Sans is installed with matplotlib and is what the charts use. It has
# Latin, Cyrillic, Hebrew and every currency symbol of the app.
FONT_DIR  = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
FONT_FILE = os.path.join(FONT_DIR, "DejaVuSans.ttf")
BOLD_FILE = os.path.join(FONT_DIR, "DejaVuSans-Bold.ttf")


def _is_emoji_part(ch: str) -> bool:
    """A picture the font doesn't have, or an invisible character that joins such pictures."""
    if ch in "\u200d\ufe0e\ufe0f":
        return True
    return (unicodedata.category(ch) in ("So", "Sk")
            and get_font(FONT_FILE).get_char_index(ord(ch)) == 0)


def drawable(text: str, fits=None) -> str:
    """
    The text in one line, without emoji, Hebrew in the order it is drawn in.
    fits(text) → bool: if given, the text is cut and ends with "…" until it fits.
    """
    text = "".join(ch for ch in text if not _is_emoji_part(ch))
    text = " ".join(text.split())
    if fits and not fits(text):
        # The longest start that fits, by halving: removing letters one by one
        # took minutes for a very long note
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if fits(text[:middle] + "…"):
                low = middle
            else:
                high = middle - 1
        text = text[:low].rstrip() + "…"
    return get_display(text)      # last: cutting must remove the END of a Hebrew text


def slice_label(percent: float) -> str:
    """
    The text on a slice of a pie chart (matplotlib's autopct). Nothing under 4%:
    such slices are thinner than the text, and the labels would overlap. The
    table next to the chart has every percentage.
    """
    return f"{percent:.0f}%" if percent >= 4 else ""
