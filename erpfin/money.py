import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .errors import ErpError

_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")

# Largest amount on one line or order: 10 trillion SEK. Far above any real
# purchase, and far enough below SQLite's 64-bit limit that report sums cannot overflow.
MAX_ORE = 10**15


def check_size(ore: int) -> None:
    if abs(ore) > MAX_ORE:
        raise ErpError(f"Amount too large: {format_amount(ore)} (max {format_amount(MAX_ORE)} SEK)")


def parse_amount(text) -> int:
    """Convert a SEK amount such as "10000" or "199.50" to integer öre."""
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        raise ErpError(f"Invalid amount: {text!r}") from None
    if not value.is_finite():
        raise ErpError(f"Invalid amount: {text!r}")
    ore = value * 100
    if ore != ore.to_integral_value():
        raise ErpError(f"Amount has more than 2 decimals: {text!r}")
    check_size(int(ore))
    return int(ore)


def format_amount(ore: int) -> str:
    """Format integer öre as SEK, e.g. 1000000 -> "10,000.00"."""
    sign = "-" if ore < 0 else ""
    ore = abs(ore)
    return f"{sign}{ore // 100:,}.{ore % 100:02d}"


def parse_date(text) -> str:
    """Check that text is a real date in YYYY-MM-DD form and return it."""
    text = str(text).strip()
    if not _DATE_PATTERN.fullmatch(text):
        raise ErpError(f"Invalid date, use YYYY-MM-DD: {text!r}")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ErpError(f"Invalid date: {text!r}") from None


def today() -> str:
    return date.today().isoformat()
