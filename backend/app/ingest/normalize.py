"""Strict parsing of billing values: exact decimals, ISO 4217 currencies, dates and tags.

Rules (see README "Financial correctness"):

* Amounts are parsed as ``Decimal`` from the text in the file; floats are never used.
* The decimal separator is ".". Thousands separators, currency symbols, NaN and infinity are rejected.
* Every row needs an ISO 4217 currency. A default currency is used only when the user explicitly chose one for
  the upload; nothing ever falls back to GBP, USD or any other currency silently.
* Timestamps with an offset are converted to UTC before taking the date. Timestamps without an offset are read in
  the import's time zone (UTC unless the user chose another). Plain dates are used as written.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Active ISO 4217 codes (plus XDR/XAU-style funds codes are deliberately excluded).
ISO_4217 = frozenset(
    [
        "AED",
        "AFN",
        "ALL",
        "AMD",
        "ANG",
        "AOA",
        "ARS",
        "AUD",
        "AWG",
        "AZN",
        "BAM",
        "BBD",
        "BDT",
        "BGN",
        "BHD",
        "BIF",
        "BMD",
        "BND",
        "BOB",
        "BRL",
        "BSD",
        "BTN",
        "BWP",
        "BYN",
        "BZD",
        "CAD",
        "CDF",
        "CHF",
        "CLP",
        "CNY",
        "COP",
        "CRC",
        "CUP",
        "CVE",
        "CZK",
        "DJF",
        "DKK",
        "DOP",
        "DZD",
        "EGP",
        "ERN",
        "ETB",
        "EUR",
        "FJD",
        "FKP",
        "GBP",
        "GEL",
        "GHS",
        "GIP",
        "GMD",
        "GNF",
        "GTQ",
        "GYD",
        "HKD",
        "HNL",
        "HTG",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "IQD",
        "IRR",
        "ISK",
        "JMD",
        "JOD",
        "JPY",
        "KES",
        "KGS",
        "KHR",
        "KMF",
        "KPW",
        "KRW",
        "KWD",
        "KYD",
        "KZT",
        "LAK",
        "LBP",
        "LKR",
        "LRD",
        "LSL",
        "LYD",
        "MAD",
        "MDL",
        "MGA",
        "MKD",
        "MMK",
        "MNT",
        "MOP",
        "MRU",
        "MUR",
        "MVR",
        "MWK",
        "MXN",
        "MYR",
        "MZN",
        "NAD",
        "NGN",
        "NIO",
        "NOK",
        "NPR",
        "NZD",
        "OMR",
        "PAB",
        "PEN",
        "PGK",
        "PHP",
        "PKR",
        "PLN",
        "PYG",
        "QAR",
        "RON",
        "RSD",
        "RUB",
        "RWF",
        "SAR",
        "SBD",
        "SCR",
        "SDG",
        "SEK",
        "SGD",
        "SHP",
        "SLE",
        "SLL",
        "SOS",
        "SRD",
        "SSP",
        "STN",
        "SVC",
        "SYP",
        "SZL",
        "THB",
        "TJS",
        "TMT",
        "TND",
        "TOP",
        "TRY",
        "TTD",
        "TWD",
        "TZS",
        "UAH",
        "UGX",
        "USD",
        "UYU",
        "UZS",
        "VES",
        "VND",
        "VUV",
        "WST",
        "XAF",
        "XCD",
        "XCG",
        "XOF",
        "XPF",
        "YER",
        "ZAR",
        "ZMW",
        "ZWG",
        "ZWL",
    ]
)

CHARGE_TYPES = ("usage", "tax", "credit", "refund", "discount", "fee", "purchase", "adjustment", "other")
PROVIDERS = ("aws", "azure", "gcp")

_DECIMAL = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?$")
_MAX_ABS = Decimal("1e13")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_COMPACT_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_SLASH_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)?$")
_UTC_SUFFIX = re.compile(r"\s+UTC$", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

MIN_DATE = date(2000, 1, 1)


class RowError(ValueError):
    """A row (or one field of it) cannot be imported. The message is shown to the user."""


@dataclass
class NormalizedRecord:
    provider: str
    account_id: str
    account_name: str
    service: str
    resource_id: str
    region: str
    usage_date: date
    usage_quantity: Decimal | None
    unit: str
    currency: str
    cost: Decimal
    discount: Decimal
    tax: Decimal
    charge_type: str
    tags: dict[str, str] = field(default_factory=dict)
    line_item_id: str = ""
    source_line: int = 0

    @property
    def net(self) -> Decimal:
        return self.cost + self.discount + self.tax

    def content_key(self) -> str:
        parts = [
            self.provider,
            self.account_id,
            self.service,
            self.resource_id,
            self.region,
            self.usage_date.isoformat(),
            self.charge_type,
            self.unit,
            canonical(self.usage_quantity),
            self.currency,
            canonical(self.cost),
            canonical(self.discount),
            canonical(self.tax),
            self.line_item_id,
        ]
        return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def canonical(value: Decimal | None) -> str:
    if value is None:
        return ""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def clean_text(value: object, max_len: int) -> str:
    """Trim, remove control characters and cap the length of a text field."""
    text = _CONTROL.sub("", str(value or "")).strip()
    return text[:max_len]


def parse_decimal(raw: str | None, field_name: str, *, required: bool = True) -> Decimal | None:
    text = (raw or "").strip()
    if not text:
        if required:
            raise RowError(f"{field_name} is empty.")
        return None
    if not _DECIMAL.match(text):
        raise RowError(
            f"{field_name} '{text[:30]}' is not a plain number. Use '.' as the decimal separator and no "
            "thousands separators or currency symbols."
        )
    try:
        value = Decimal(text)
    except InvalidOperation as exc:  # pragma: no cover - the regex already rejects these
        raise RowError(f"{field_name} '{text[:30]}' is not a number.") from exc
    if not value.is_finite() or abs(value) >= _MAX_ABS:
        raise RowError(f"{field_name} '{text[:30]}' is out of range.")
    return value + 0  # normalises -0 to 0


def parse_currency(raw: str | None, default: str | None) -> str:
    text = (raw or "").strip().upper()
    if not text:
        if default:
            return default
        raise RowError(
            "The currency is missing. Add a currency column, or choose the file's currency explicitly when "
            "uploading (CloudCost never assumes one)."
        )
    if text not in ISO_4217:
        raise RowError(f"'{text[:10]}' is not an ISO 4217 currency code.")
    return text


def get_zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown time zone '{name}'.") from exc


def parse_usage_date(
    raw: str | None, *, zone: ZoneInfo, slash_order: str | None = None, field_name: str = "Usage date"
) -> date:
    """Parse a usage date or timestamp and return the UTC calendar date.

    ``slash_order`` is "MDY" or "DMY" for slash-separated dates; without it they are rejected as ambiguous.
    """
    text = (raw or "").strip()
    if not text:
        raise RowError(f"{field_name} is empty.")
    result: date | None = None
    m = _ISO_DATE.match(text) or _COMPACT_DATE.match(text)
    if m:
        result = _make_date(int(m.group(1)), int(m.group(2)), int(m.group(3)), text, field_name)
    elif _SLASH_DATE.match(text):
        sm = _SLASH_DATE.match(text)
        assert sm is not None
        if slash_order not in ("MDY", "DMY"):
            raise RowError(
                f"{field_name} '{text[:30]}' is ambiguous (month/day or day/month?). Choose the date format "
                "when uploading, or use YYYY-MM-DD."
            )
        a, b, year = int(sm.group(1)), int(sm.group(2)), int(sm.group(3))
        month, day = (a, b) if slash_order == "MDY" else (b, a)
        result = _make_date(year, month, day, text, field_name)
    else:
        candidate = _UTC_SUFFIX.sub("+00:00", text)
        if candidate.endswith(("Z", "z")):
            candidate = candidate[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise RowError(f"{field_name} '{text[:40]}' is not a recognised date or timestamp.") from exc
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=zone)
        result = moment.astimezone(UTC).date()
    if result < MIN_DATE or result > datetime.now(UTC).date() + timedelta(days=400):
        raise RowError(f"{field_name} '{text[:30]}' is outside the plausible range.")
    return result


def _make_date(year: int, month: int, day: int, text: str, field_name: str) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise RowError(f"{field_name} '{text[:30]}' is not a valid date.") from exc


def parse_tags(raw: str | None) -> dict[str, str]:
    """Tags as JSON object, JSON list of {key, value}, Azure's brace-less "k": "v" list, or k=v;k2=v2."""
    text = (raw or "").strip()
    if not text:
        return {}
    parsed: object = None
    for candidate in (text, "{" + text + "}"):
        try:
            parsed = json.loads(candidate)
            break
        except (json.JSONDecodeError, RecursionError):
            continue
    pairs: list[tuple[object, object]] = []
    if isinstance(parsed, dict):
        pairs = list(parsed.items())
    elif isinstance(parsed, list):
        pairs = [(i.get("key"), i.get("value")) for i in parsed if isinstance(i, dict)]
    elif parsed is None:
        for part in re.split(r"[;|]", text):
            if "=" in part:
                k, v = part.split("=", 1)
                pairs.append((k, v))
            elif ":" in part:
                k, v = part.split(":", 1)
                pairs.append((k, v))
    tags: dict[str, str] = {}
    for k, v in pairs[:50]:
        key = clean_text(k, 128)
        if key:
            tags[key] = clean_text("" if v is None else v, 256)
    return tags


def normalise_provider(raw: str | None) -> str:
    text = (raw or "").strip().lower()
    if text in PROVIDERS:
        return text
    if "amazon" in text or text.startswith("aws"):
        return "aws"
    if "azure" in text or "microsoft" in text:
        return "azure"
    if "google" in text or text in ("gcp", "gcloud"):
        return "gcp"
    raise RowError(f"Unknown provider '{(raw or '')[:30]}'. Use aws, azure or gcp.")


def split_amount(charge_type: str, amount: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """Place a single billed amount into (cost, discount, tax) according to the charge type."""
    zero = Decimal(0)
    if charge_type == "tax":
        return zero, zero, amount
    if charge_type in ("credit", "discount"):
        return zero, amount, zero
    return amount, zero, zero
