import pytest

from gestao.domain.formats import format_brl, parse_brl


@pytest.mark.parametrize(
    ("raw", "cents"),
    [
        ("R$ 1.234,56", 123456),
        ("1.500", 150000),
        ("1500.5", 150050),
        ("80", 8000),
        (12.3, 1230),
        ("", 0),
    ],
)
def test_parse_brl(raw, cents):
    assert parse_brl(raw) == cents


def test_format_brl():
    assert format_brl(1234567) == "R$ 12.345,67"
    assert format_brl(-50) == "-R$ 0,50"
