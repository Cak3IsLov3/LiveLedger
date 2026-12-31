from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from liveledger.core.importer import CARD_FIELDS, REPORT_FIELDS, guess_mapping, parse_cards, parse_money, parse_report, read_csv


@pytest.mark.parametrize("text, amount", [
    ("12", "12"), ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1.234.567,89", "1234567.89"),
    ("5,5", "5.5"), ("1.234", "1234"), ("0.123", "0.123"), ("€ 12,50", "12.50"), ("12,50 €", "12.50"),
    ("$1,000", "1000"), ("US$ 3.00", "3.00"), ("EUR 7", "7"), ("-3.20", "-3.20"), ("-€3,20", "-3.20"),
    ("(4.00)", "-4.00"), ("5,00-", "-5.00"), ("1 234,50", "1234.50"), ("1'234.50", "1234.50"), (".50", "0.50"),
])
def test_amounts(text, amount):
    assert parse_money(text) == D(amount)


@pytest.mark.parametrize("text", ["", "abc", "1.2.3", "1,2,3.4", "12a", "5-3", "nan"])
def test_not_an_amount(text):
    with pytest.raises(ValueError):
        parse_money(text)


@given(st.decimals(D("-999999"), D("999999"), places=2))
def test_english_and_german_formats_agree(amount):
    english = f"{amount:,.2f}"
    german = english.translate(str.maketrans(",.", ".,"))
    assert parse_money(english) == parse_money(german) == amount


def load(text: str, encoding="utf-8"):
    headers, rows = read_csv(text.encode(encoding))
    return parse_report(rows, guess_mapping(headers, REPORT_FIELDS))


def test_renamed_and_reordered_columns_give_the_same_rows():
    download, _ = load("ORDER_ID,LISTING_TITLE,POST_COUPON_PRICE,COMMISSION_FEE,PAYMENT_PROCESSING_FEE\n1,Card A,10.00,0.80,0.59\n")
    help_page, _ = load("Payment Processing Fee;Commission Fee;Post Coupon Price;Listing Title;Order ID\n0,59;0,80;10,00;Card A;1\n")
    assert download == help_page
    assert download[0].fee == D("1.39")


def test_empty_rows_and_bad_rows():
    rows, errors = load("title,price\n\nCard A,5\n,,\nCard B,cheap\nCard C,\n")
    assert [row.title for row in rows] == ["Card A"]
    assert [error.row for error in errors] == [5, 6]
    assert "price" in errors[0].message


def test_row_kinds():
    rows, errors = load(
        "type,order id,title,price,transaction amount\n"
        "ORDER_EARNINGS,1,Card,10,8.61\nORDER_REFUND,1,Card,10,-8.61\nTIPS,,,,3\nCANCELLED,2,Card,10,\n"
    )
    assert not errors
    assert [(row.kind, row.price, row.net) for row in rows] == [
        ("sale", D(10), D("8.61")), ("refund", D(-10), D("-8.61")), ("other", D(3), D(3)),
    ]


def test_same_file_gives_the_same_keys_and_equal_lines_stay_apart():
    text = "title,price,buyer\nBooster,5,ann\nBooster,5,ann\n"
    keys = [row.key for row in load(text)[0]]
    assert len(set(keys)) == 2
    assert keys == [row.key for row in load(text)[0]]


def test_windows_encoding():
    assert load("title;price\nPokémon;€ 5,00\n", "cp1252")[0][0].title == "Pokémon"


def test_missing_required_column_and_empty_file():
    with pytest.raises(ValueError, match="price"):
        load("title\nCard\n")
    with pytest.raises(ValueError, match="empty"):
        read_csv(b"\n\n")


def test_card_rows():
    headers, rows = read_csv(b"Name,Cost basis,Set\nEmberfox,4.50,Base\nNo cost,,Base\nNegative,-1,Base\n")
    cards, errors = parse_cards(rows, guess_mapping(headers, CARD_FIELDS))
    assert [(c.name, c.cost, c.set_name) for c in cards] == [("Emberfox", D("4.50"), "Base")]
    assert [e.row for e in errors] == [3, 4]
