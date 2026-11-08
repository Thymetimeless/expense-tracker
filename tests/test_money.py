import pytest

from app.money import format_minor, parse_amount_minor


@pytest.mark.parametrize(
    "text, expected",
    [
        ("12", 1200),
        ("12.5", 1250),
        ("12.50", 1250),
        ("0.01", 1),
        ("1,234.50", 123450),
        (" 99 ", 9900),
        ("1 000", 100000),
    ],
)
def test_parse_valid(text, expected):
    assert parse_amount_minor(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "0", "0.00", "-5", "1.234", "abc", "1e3", "1.", ".5", "12,34,5x", "NaN", "inf"],
)
def test_parse_invalid(text):
    with pytest.raises(ValueError):
        parse_amount_minor(text)


def test_parse_none():
    with pytest.raises(ValueError):
        parse_amount_minor(None)


def test_format():
    assert format_minor(123450) == "1,234.50"
    assert format_minor(5) == "0.05"
    assert format_minor(0) == "0.00"
    assert format_minor(-250) == "-2.50"
