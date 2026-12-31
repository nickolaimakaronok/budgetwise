"""
tests/test_csv_western.py
Western European files in the old Windows encoding (Windows-1252) used to be
read as Hebrew or Cyrillic: "Bäcker" turned into "Bהcker".
Run with: python -m pytest tests/test_csv_western.py -v
"""

import pytest
from peewee import SqliteDatabase

from models.models import ALL_MODELS, Transaction, User
from services.csv_import_service import (
    ENCODING_LABELS, SIGN_SIGNED, detect_encoding, import_transactions, read_csv_preview,
)

GERMAN_CSV = ("Buchungstag;Betrag;Empfänger\n"
              "01.03.2026;-4,50;Bäcker Müller\n"
              "02.03.2026;-12,00;Straßenbahn Köln 5 €\n")

test_db = SqliteDatabase(":memory:")


@pytest.fixture(autouse=True)
def setup_db():
    test_db.bind(ALL_MODELS, bind_refs=False, bind_backrefs=False)
    test_db.connect()
    test_db.create_tables(ALL_MODELS)
    yield
    test_db.drop_tables(ALL_MODELS)
    test_db.close()


def test_import_german_file_end_to_end(tmp_path):
    path = tmp_path / "sparkasse.csv"
    path.write_bytes(GERMAN_CSV.encode("cp1252"))
    preview = read_csv_preview(str(path))
    assert preview["encoding"] == "cp1252" and "cp1252" in ENCODING_LABELS
    assert preview["headers"][2] == "Empfänger"

    user = User.create(name="Nick", currency="EUR")
    result = import_transactions(user, str(path), 0, 1, 2, "%d.%m.%Y", sign_mode=SIGN_SIGNED)
    assert result["imported"] == 2
    assert sorted(tx.note for tx in Transaction.select()) == ["Bäcker Müller", "Straßenbahn Köln 5 €"]


@pytest.mark.parametrize("text", [
    "Bäcker",                                    # a single letter is enough
    "ÄRZTEHAUS;ÖPNV;ÜBERWEISUNG",                # capitals
    "Café à Orléans;Boulangerie Lefèvre",        # French: "à" is a word of its own
    "Señor Muñoz;Peluquería",                    # Spanish
])
def test_western_text(text):
    assert detect_encoding(text.encode("cp1252")) == "cp1252"


@pytest.mark.parametrize("text, encoding", [
    ("תאריך;Amount;שופרסל Online;Wolt תל אביב;IKEA", "cp1255"),
    ("Дата;Amount;Кофе Starbucks;IKEA Химки;Wi-Fi", "cp1251"),
])
def test_latin_words_next_to_other_alphabets_change_nothing(text, encoding):
    assert detect_encoding(text.encode(encoding)) == encoding
