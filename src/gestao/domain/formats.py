"""Dinheiro e datas no formato brasileiro. Dinheiro é sempre inteiro em centavos."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from gestao.i18n import current, t

_MONTHS = (
    "jan.",
    "fev.",
    "mar.",
    "abr.",
    "mai.",
    "jun.",
    "jul.",
    "ago.",
    "set.",
    "out.",
    "nov.",
    "dez.",
)
_MONTH_NAMES = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
_THOUSANDS_ONLY = re.compile(r"^\d{1,3}(\.\d{3})+$")


def parse_brl(raw: str | int | float | None) -> int:
    """Converte "R$ 1.234,56", "1234.56", "1.500" ou 1500 em centavos."""
    if raw is None or raw == "":
        return 0
    if isinstance(raw, int | float):
        return abs(round(Decimal(str(raw)) * 100))

    text = re.sub(r"[R$\s]", "", raw)
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif _THOUSANDS_ONLY.match(text):
        text = text.replace(".", "")
    try:
        return abs(round(Decimal(text) * 100))
    except InvalidOperation:
        raise ValueError(f"Valor inválido: {raw!r}. Use algo como 1.250,00.") from None


def format_brl(cents: int | None) -> str:
    if cents is None:
        return ""
    whole, fraction = divmod(abs(cents), 100)
    grouped = f"{whole:,}".replace(",", ".")
    sign = "-" if cents < 0 else ""
    return f"{sign}R$ {grouped},{fraction:02d}"


def parse_number(raw: str | int | float) -> int | float:
    """Converte "1.234,5", "1234.5", "-3" ou 12 num número."""
    text = re.sub(r"\s", "", str(raw))
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif _THOUSANDS_ONLY.match(text):
        text = text.replace(".", "")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"Número inválido: {raw!r}.") from None
    if not value.is_finite() or abs(value) > 10**15:
        raise ValueError(f"Número inválido: {raw!r}.")
    return int(value) if value == value.to_integral_value() else float(value)


def format_number(value: int | float | None) -> str:
    if value is None:
        return ""
    whole, _, fraction = f"{Decimal(str(value)):f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", ".")
    sign = "-" if whole == "-0" else ""  # -0,5: o sinal se perde no inteiro
    fraction = fraction.rstrip("0")
    return f"{sign}{grouped},{fraction}" if fraction else f"{sign}{grouped}"


def format_date(value: date | None) -> str:
    if value is None:
        return ""
    if current() != "pt":
        return f"{value.day} {month_label(value)} {value.year}"
    return f"{value.day} de {_MONTHS[value.month - 1]} de {value.year}"


def month_label(value: date) -> str:
    return t(_MONTHS[value.month - 1]).rstrip(".")


def month_name(value: date) -> str:
    return t(_MONTH_NAMES[value.month - 1])


def compact_brl(cents: int) -> str:
    """Valor curto para eixos de gráfico: "R$ 500", "R$ 1,5 mil", "R$ 2 mi"."""
    value = abs(cents) / 100
    sign = "-" if cents < 0 else ""
    for limit, suffix in ((1_000_000, t(" mi")), (1_000, t(" mil")), (1, "")):
        if value >= limit:
            text = f"{value / limit:.1f}".rstrip("0").rstrip(".").replace(".", ",")
            return f"{sign}R$ {text}{suffix}"
    return "R$ 0"
