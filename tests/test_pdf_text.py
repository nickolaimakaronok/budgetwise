"""
tests/test_pdf_text.py
Everything the user types can be printed in the PDF report.
Before, "<b>Nick" as a name crashed it, and ₪, ₽, Cyrillic and Hebrew came out
as black squares, because the built-in PDF fonts only have Latin letters.
Run with: python -m pytest tests/test_pdf_text.py -v
"""

from datetime import date

import pytest
from peewee import SqliteDatabase
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.textobject import PDFTextObject

from models.models import ALL_MODELS, Category, User
from services import pdf_service
from services.transaction_service import add_transaction

test_db = SqliteDatabase(":memory:")


@pytest.fixture(autouse=True)
def setup_db():
    test_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    test_db.connect()
    test_db.create_tables(ALL_MODELS)
    yield
    test_db.drop_tables(ALL_MODELS)
    test_db.close()


@pytest.fixture
def printed(monkeypatch):
    """Every (font, text) that ReportLab really writes into the file."""
    seen, real = [], PDFTextObject._formatText

    def spy(self, text):
        seen.append((self._fontname, text if isinstance(text, str) else text.decode("utf-8")))
        return real(self, text)

    monkeypatch.setattr(PDFTextObject, "_formatText", spy)
    return seen


def _report(tmp_path, name="Nick", currency="USD", category="Food", icon="🛒", note="lunch"):
    user = User.create(name=name, currency=currency)
    cat = Category.create(user=user, name=category, icon=icon, color="#16A34A", type="expense")
    add_transaction(user, "expense", 1550, cat, date(2026, 3, 5), note)
    pdf_service.generate_monthly_report(user, 2026, 3, str(tmp_path / "report.pdf"))


def _text(printed):
    return "\n".join(text for _, text in printed)


def _squares(printed):
    """The characters the font they are written in doesn't have."""
    missing = set()
    for font_name, text in printed:
        font = pdfmetrics.getFont(font_name)
        for ch in text:
            if isinstance(font, TTFont):
                known = ord(ch) in font.face.charToGlyph
            else:
                known = ch.encode("cp1252", "ignore") != b""
            if not known:
                missing.add(ch)
    return missing


@pytest.mark.parametrize("name", ["<b>Nick", "Nick</b>", "Tom & Jerry", "a < b", "&lt;"])
def test_markup_in_the_name_is_plain_text(tmp_path, printed, name):
    _report(tmp_path, name=name)
    assert name in _text(printed).replace("\n", " ") or name in _text(printed).replace("\n", "")


@pytest.mark.parametrize("currency, symbol", [("ILS", "₪"), ("RUB", "₽"), ("EUR", "€"), ("BYN", "Br")])
def test_currency_symbols(tmp_path, printed, currency, symbol):
    _report(tmp_path, currency=currency)
    assert symbol in _text(printed)
    assert _squares(printed) == set()


def test_cyrillic_and_german(tmp_path, printed):
    _report(tmp_path, name="Николай", category="Кафе", note="Frühstück für zwei, ёлка")
    text = _text(printed)
    assert "Николай" in text and "Кафе" in text and "Frühstück für zwei, ёлка" in text
    assert _squares(printed) == set()


def test_hebrew_is_written_right_to_left(tmp_path, printed):
    """A PDF draws letters from left to right, so Hebrew must be handed over reversed."""
    _report(tmp_path, category="אוכל", note="קפה 25 Aroma")
    text = _text(printed)
    assert "אוכל"[::-1] in text
    assert "Aroma 25 " + "קפה"[::-1] in text or "25 Aroma " + "קפה"[::-1] in text   # "25" isn't reversed
    assert _squares(printed) == set()


def test_emoji_leave_no_squares(tmp_path, printed):
    _report(tmp_path, category="🍕 Pizza", icon="✈️", note="👨‍👩‍👧 dinner 👍🏽")
    text = _text(printed)
    assert "Pizza" in text and "dinner" in text
    assert _squares(printed) == set()


def test_pie_chart_text_has_no_missing_glyphs(tmp_path, recwarn):
    _report(tmp_path, category="🍕 Еда אוכל")
    assert [str(w.message) for w in recwarn if "Glyph" in str(w.message)] == []


def test_long_text_stays_in_its_column(tmp_path, printed):
    _report(tmp_path, category="Щ" * 60, note="Ш" * 60)
    width = 17 / 2.54 * 72                                       # A4 without the margins
    for font_name, text in printed:
        if "Щ" in text:
            assert pdfmetrics.stringWidth(text, font_name, 9) < 0.55 * width
        if "Ш" in text:
            assert text.endswith("…")
            assert pdfmetrics.stringWidth(text, font_name, 9) < 0.40 * width


def test_line_breaks_in_a_note_become_spaces(tmp_path, printed):
    _report(tmp_path, note="first\nsecond")
    assert "first second" in _text(printed)


def test_pdf_pie_has_no_percentage_on_small_slices(monkeypatch):
    from matplotlib.axes import Axes
    labels, real = [], Axes.pie

    def spy(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        labels.extend(text.get_text() for text in result[2])
        return result
    monkeypatch.setattr(Axes, "pie", spy)

    pdf_service._pie_chart_image(
        [{"category": None, "spent_cents": cents, "color": "#16A34A"} for cents in (9700, 200, 100)])
    assert labels == ["97%", "", ""]


@pytest.mark.parametrize("categories", range(1, 16))
def test_transactions_heading_is_on_the_page_of_its_rows(tmp_path, monkeypatch, categories):
    """Each category moves the heading further down the page, over the page break."""
    from reportlab.pdfgen.canvas import Canvas
    pages, real_text, real_page = {}, PDFTextObject._formatText, Canvas.showPage
    page = [1]

    def text_spy(self, text):
        text = text if isinstance(text, str) else text.decode("utf-8")
        pages.setdefault(text, page[0])
        return real_text(self, text)

    def page_spy(self):
        page[0] += 1
        return real_page(self)
    monkeypatch.setattr(PDFTextObject, "_formatText", text_spy)
    monkeypatch.setattr(Canvas, "showPage", page_spy)

    user = User.create(name="Nick", currency="USD")
    for i in range(categories):
        cat = Category.create(user=user, name=f"Cat{i}", type="expense")
        add_transaction(user, "expense", 1000, cat, date(2026, 3, 1 + i), f"note{i}")
    pdf_service.generate_monthly_report(user, 2026, 3, str(tmp_path / "report.pdf"))

    newest = f"note{categories - 1}"                             # the first row of the table
    heading = next(p for text, p in pages.items() if "All" in text and "Transactions" in text or text == "All")
    assert heading == pages[newest]
