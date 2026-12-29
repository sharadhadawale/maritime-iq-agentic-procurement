"""Finds named fields in parsed pages: rules first, then a model for permitted gaps.

A value is kept only with the page and line it came from. Nothing is guessed: a
field that cannot be read stays empty, with a status that says why.
"""

import logging
import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel

from app.demo_data import CURRENCIES, DELIVERY_TERMS, UNITS
from app.model_gateway import FieldRequest, ModelError, ModelProvider
from app.names import normalise_name, reference_key
from app.parsing import REMOVED, Page, Parsed, remove_bank_details

logger = logging.getLogger(__name__)
SCHEMA_VERSION = "1"

FieldStatus = Literal["VALID", "MISSING", "INVALID", "AMBIGUOUS", "CONFLICT"]
Kind = Literal[
    "REGISTRATION",
    "QUALITY_CERTIFICATE",
    "TRADE_REGISTRATION",
    "TECHNICAL_SPECIFICATION",
    "COMPLIANCE",
    "QUESTIONNAIRE",
    "QUOTATION",
    "PURCHASE_SUPPORT",
]


class ExtractedField(BaseModel):
    name: str
    required: bool
    status: FieldStatus
    value: Any = None  # text, a list of specifications, or a list of quoted lines
    page: int | None = None
    quote: str | None = None  # the line on the page that holds the value
    method: Literal["RULE", "MODEL", "HUMAN"] | None = None
    note: str | None = None


class Extraction(BaseModel):
    fields: list[ExtractedField]
    model_used: bool = False
    model_failed: bool = False


class Unreadable(Exception):
    def __init__(self, status: FieldStatus, note: str):
        super().__init__(note)
        self.status, self.note = status, note


# --- Reading one value


def read_text(raw: str) -> str:
    text = " ".join(raw.split())
    if not 2 <= len(text) <= 300:
        raise Unreadable("INVALID", "The length is not plausible.")
    return text


def read_reference(raw: str) -> str:
    text = " ".join(raw.split())
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./-]{2,39}", text) or not re.search(r"\d", text):
        raise Unreadable("INVALID", "This does not look like a reference number.")
    return text


def read_date(raw: str) -> str:
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", raw.strip().rstrip("."))
    if match := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text):
        first, second = int(match[1]), int(match[2])
        if first <= 12 and second <= 12 and first != second:
            raise Unreadable("AMBIGUOUS", f"{text} could be day or month first.")
        text = f"{max(first, second)}.{min(first, second)}.{match[3]}"
    for pattern in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%d-%b-%Y", "%d.%m.%Y"):
        try:
            return str(datetime.strptime(text, pattern).date())  # noqa: DTZ007 - a plain date
        except ValueError:
            continue
    raise Unreadable("INVALID", "This is not a date in a known format.")


def read_amount(raw: str) -> str:
    text = re.sub(r"[A-Z]{3}|\s", "", raw.strip())
    if re.fullmatch(r"\d{1,3}\.\d{3}", text):
        raise Unreadable("AMBIGUOUS", f"{text} could use a decimal point or a thousands point.")
    if re.fullmatch(r"\d{1,3}(\.\d{3})*,\d{2}", text):
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise Unreadable("INVALID", "This is not an amount.") from None
    if not amount.is_finite() or not 0 < amount < Decimal("1e12"):
        raise Unreadable("INVALID", "The amount is not plausible.")
    return str(amount)


def read_currency(raw: str) -> str:
    found = set(re.findall(r"\b[A-Z]{3}\b", raw)) & set(CURRENCIES)
    if len(found) == 1:
        return found.pop()
    if "$" in raw:
        raise Unreadable("AMBIGUOUS", "'$' does not say which dollar.")
    raise Unreadable("INVALID", f"Use one of {', '.join(CURRENCIES)}.")


def _number_with(unit: str, factor: dict[str, int]) -> Callable[[str], str]:
    def read(raw: str) -> str:
        match = re.fullmatch(rf"(\d{{1,4}})\s*({'|'.join(factor)})?s?\b.*", raw.strip().lower())
        if not match:
            raise Unreadable("INVALID", f"This is not a number of {unit}.")
        if match[2] is None:
            raise Unreadable("AMBIGUOUS", f"It does not say whether this is in {unit}.")
        return str(int(match[1]) * factor[match[2]])

    return read


read_days = _number_with("days", {"calendar day": 1, "day": 1, "week": 7})
read_months = _number_with("months", {"month": 1, "year": 12})


def read_terms(raw: str) -> str:
    match = re.match(rf"\s*({'|'.join(DELIVERY_TERMS)})\b", raw)
    if not match:
        raise Unreadable("INVALID", "This is not a standard delivery term, such as DAP.")
    return match[1]


def read_email(raw: str) -> str:
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", raw.strip()):
        raise Unreadable("INVALID", "This is not an email address.")
    return raw.strip().lower()


def read_phone(raw: str) -> str:
    if not re.fullmatch(r"[0-9+() -]{6,30}", raw.strip()):
        raise Unreadable("INVALID", "This is not a telephone number.")
    return raw.strip()


def read_specifications(raw: str) -> list[dict[str, str]]:
    """'Name: value' on each line. A reviewer's correction arrives this way."""
    specs = []
    for line in filter(None, map(str.strip, raw.splitlines())):
        name, colon, value = line.partition(":")
        if not colon or not name.strip() or not value.strip():
            raise Unreadable("INVALID", "Write one 'Name: value' on each line.")
        specs.append({"name": name.strip()[:100], "value": value.strip()[:100]})
    if not specs:
        raise Unreadable("INVALID", "Write one 'Name: value' on each line.")
    return specs


# --- What to look for


class Rule(NamedTuple):
    meaning: str
    labels: str  # alternatives, as a regular expression
    read: Callable[[str], Any]
    model_allowed: bool = False


_NO = r"(?:number|no\.?)"
RULES: dict[str, Rule] = {
    "supplier_name": Rule(
        "Legal name of the supplier",
        r"supplier(?: name)?|company(?: name)?|legal name|certificate holder|issued to"
        r"|manufacturer",
        read_text,
        True,
    ),
    "registration_number": Rule(
        "Company or trade registration number of the supplier",
        rf"(?:company |trade |business )?registration {_NO}",
        read_reference,
        True,
    ),
    "country": Rule(
        "Country where the supplier is registered",
        r"country(?: of (?:registration|incorporation))?",
        read_text,
        True,
    ),
    "contact_name": Rule("Contact person", r"contact(?: person| name)?", read_text),
    "contact_email": Rule("Contact email", r"e-?mail(?: address)?|contact email", read_email),
    "contact_phone": Rule("Contact telephone", r"(?:tele)?phone|contact phone", read_phone),
    "product_scope": Rule(
        "Products and services covered",
        r"(?:product |certified )?scope|products and services|scope of supply",
        read_text,
        True,
    ),
    "certificate_type": Rule(
        "Type of certificate", r"certificate type|type of certificate|cover", read_text, True
    ),
    "certificate_number": Rule(
        "Certificate number", rf"certificate {_NO}|policy {_NO}", read_reference, True
    ),
    "issuing_organization": Rule(
        "Organisation that issued the document",
        r"issued by|issuing (?:organi[sz]ation|body|authority)|certification body|insurer",
        read_text,
        True,
    ),
    "issue_date": Rule(
        "Date of issue", r"issue date|date of issue|issued on|valid from", read_date, True
    ),
    "expiry_date": Rule(
        "Date on which the document expires",
        r"expiry date|expires(?: on)?|date of expiry|valid until|valid to",
        read_date,
        True,
    ),
    "product": Rule("Product described", r"product(?: name)?|model", read_text, True),
    "technical_specifications": Rule(
        "Technical specifications", r"(?!)", read_specifications
    ),  # read from tables and sections, not from one label
    "quotation_number": Rule(
        "Quotation number", rf"quotation {_NO}|quote {_NO}|offer {_NO}", read_reference
    ),
    "order_reference": Rule(
        "Purchase order reference", rf"(?:purchase )?order (?:reference|{_NO})", read_reference
    ),
    "currency": Rule("Currency of the prices", r"currency", read_currency),
    "quoted_lines": Rule("Quoted items", r"(?!)", read_text),
    "quoted_total": Rule(
        "Total price", r"(?:grand |quoted )?total(?: price)?|total amount", read_amount
    ),
    "delivery_days": Rule(
        "Promised delivery time", r"delivery(?: time)?|lead time|delivery commitment", read_days
    ),
    "delivery_terms": Rule(
        "Delivery terms", r"delivery terms?|incoterms?|terms of delivery", read_terms
    ),
    "warranty_months": Rule("Warranty", r"warranty(?: period)?|guarantee", read_months),
}


class KindRule(NamedTuple):
    label: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    commercial: bool = False  # Prices: never shown to JCDS and never sent to a model.


KINDS: dict[str, KindRule] = {
    "REGISTRATION": KindRule(
        "Supplier registration form",
        ("supplier_name", "registration_number", "country"),
        ("contact_name", "contact_email", "contact_phone", "product_scope"),
    ),
    "QUALITY_CERTIFICATE": KindRule(
        "Quality or product certificate",
        (
            "supplier_name",
            "certificate_type",
            "certificate_number",
            "issuing_organization",
            "issue_date",
            "expiry_date",
        ),
        ("product_scope", "country"),
    ),
    "TRADE_REGISTRATION": KindRule(
        "Trade registration certificate",
        ("supplier_name", "registration_number", "country", "issuing_organization", "issue_date"),
        ("expiry_date",),
    ),
    "TECHNICAL_SPECIFICATION": KindRule(
        "Equipment technical specification",
        ("supplier_name", "product", "technical_specifications"),
        ("warranty_months",),
    ),
    "COMPLIANCE": KindRule(
        "Compliance document",
        ("supplier_name", "certificate_type", "issuing_organization", "expiry_date"),
        ("certificate_number", "issue_date"),
    ),
    "QUESTIONNAIRE": KindRule(
        "Evaluation questionnaire",
        ("supplier_name",),
        ("country", "contact_name", "contact_email", "product_scope"),
    ),
    "QUOTATION": KindRule(
        "Technical quotation",
        (
            "supplier_name",
            "quotation_number",
            "currency",
            "quoted_lines",
            "quoted_total",
            "delivery_days",
            "delivery_terms",
            "warranty_months",
        ),
        ("expiry_date", "technical_specifications"),
        commercial=True,
    ),
    "PURCHASE_SUPPORT": KindRule(
        "Purchase supporting document",
        ("supplier_name", "order_reference"),
        ("issue_date",),
        commercial=True,
    ),
}


# --- Rules


class Found(NamedTuple):
    raw: Any
    page: int
    quote: str


def _pairs(page: Page) -> list[tuple[str, str, str]]:
    """(label, value, line) for 'Label: value', and for a value on the next line."""
    lines = page.text.splitlines()
    pairs = []
    for i, line in enumerate(lines):
        label, colon, value = line.partition(":")
        if colon and value.strip():
            pairs.append((label.strip(), value.strip(), line))
        elif i + 1 < len(lines) and ":" not in lines[i + 1] and lines[i + 1] != REMOVED:
            pairs.append((label.strip(), lines[i + 1].strip(), f"{line} {lines[i + 1]}"))
    return pairs


def _specifications(page: Page) -> list[Found]:
    specs = []
    for table in page.tables:
        header = [c.lower() for c in table.rows[0]] if table.rows else []
        if not header or not re.match(r"specification|parameter|characteristic", header[0]):
            continue
        for row in table.rows[1:]:
            if len(row) >= 2 and row[0] and row[1]:
                specs.append({"name": row[0], "value": " ".join(filter(None, row[1:]))})
    if not specs:  # A scan has no tables, so read the lines below the heading.
        inside = False
        for line in page.text.splitlines():
            if re.fullmatch(r"technical (specifications?|data):?", line.strip().lower()):
                inside = True
            elif inside:
                name, colon, value = line.partition(":")
                if not colon or not value.strip():
                    break
                specs.append({"name": name.strip(), "value": value.strip()})
    names = ", ".join(s["name"] for s in specs)
    return [Found(specs, page.page, names)] if specs else []


_COLUMNS = {
    "item": r"item|description|product",
    "quantity": r"quantity|qty",
    "unit": r"units?|uom",
    "unit_price": r"unit price|price per unit",
    "line_total": r"(?:line )?total|amount",
}


def _quoted_lines(page: Page) -> list[Found]:
    for table in page.tables:
        if not table.rows:
            continue
        header = [re.sub(r"\s*\(.*\)", "", " ".join(c.lower().split())) for c in table.rows[0]]
        columns = {
            name: next((i for i, h in enumerate(header) if re.fullmatch(pattern, h)), None)
            for name, pattern in _COLUMNS.items()
        }
        if any(columns[c] is None for c in ("item", "quantity", "unit", "unit_price")):
            continue
        rows = [
            {name: row[i] for name, i in columns.items() if i is not None}
            for row in table.rows[1:]
            if len(row) == len(header) and row[columns["item"]]
        ]
        if rows:
            return [Found(rows, page.page, ", ".join(r["item"] for r in rows))]
    return []


def _read_lines(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    read = []
    for row in rows:
        unit = row["unit"].strip().upper()
        if unit not in UNITS:
            raise Unreadable("INVALID", f"Unit '{row['unit']}' is not one of {', '.join(UNITS)}.")
        read.append(
            {
                "item": read_text(row["item"]),
                "quantity": read_amount(row["quantity"]),
                "unit": unit,
                "unit_price": read_amount(row["unit_price"]),
            }
        )
    return read


def _candidates(name: str, pages: list[Page]) -> list[Found]:
    if name == "technical_specifications":
        return [f for p in pages for f in _specifications(p)]
    if name == "quoted_lines":
        return [f for p in pages for f in _quoted_lines(p)]
    label = re.compile(rf"(?:{RULES[name].labels})", re.IGNORECASE)
    found = [
        Found(value, page.page, line)
        for page in pages
        for text, value, line in _pairs(page)
        if label.fullmatch(text)
    ]
    if name == "currency" and not found:  # 'Total: USD 100.00' also states it.
        found = _candidates("quoted_total", pages)
    return found


def _same(name: str, value: Any) -> Any:
    return normalise_name(value) if name == "supplier_name" else str(value).casefold()


def _choose(name: str, required: bool, found: list[Found], method: str) -> ExtractedField:
    field = ExtractedField(name=name, required=required, status="MISSING")
    read, problems = [], []
    for candidate in found:
        try:
            if name == "quoted_lines":
                value = _read_lines(candidate.raw)
            elif name == "technical_specifications":
                value = candidate.raw
            else:
                value = RULES[name].read(candidate.raw)
            read.append((value, candidate))
        except Unreadable as exc:
            problems.append((exc, candidate))
    if len({_same(name, value) for value, _ in read}) > 1:
        shown = "; ".join(f"{v} (page {c.page})" for v, c in read) if len(read) < 5 else "several"
        field.status, field.note = "CONFLICT", f"The document gives different values: {shown}."
        field.page, field.quote, field.method = read[0][1].page, read[0][1].quote, method
    elif read:
        value, candidate = read[0]
        field = field.model_copy(
            update={
                "status": "VALID",
                "value": value,
                "page": candidate.page,
                "quote": candidate.quote[:300],
                "method": method,
            }
        )
    elif problems:
        problem, candidate = problems[0]
        field.status, field.note = problem.status, problem.note
        field.page, field.quote, field.method = candidate.page, candidate.quote[:300], method
    return field


def extract_by_rules(kind: str, pages: list[Page]) -> list[ExtractedField]:
    rule = KINDS[kind]
    return [
        _choose(name, name in rule.required, _candidates(name, pages), "RULE")
        for name in (*rule.required, *rule.optional)
    ]


def correct(field: ExtractedField, raw: str) -> ExtractedField:
    """A reviewer's own value goes through the same checks."""
    if field.name == "quoted_lines":
        raise Unreadable("INVALID", "Quoted lines cannot be typed in. Upload a readable file.")
    value = RULES[field.name].read(raw)
    return field.model_copy(
        update={"value": value, "status": "VALID", "method": "HUMAN", "note": None}
    )


# --- Model, for gaps only


def _located(text: str, page: Page) -> str | None:
    """The line that holds the text, or None if the page does not contain it."""
    wanted = " ".join(text.split())
    if not wanted or wanted not in " ".join(page.text.split()):
        return None
    return next((line for line in page.text.splitlines() if wanted in line), wanted)


async def extract(client_id: str, kind: str, parsed: Parsed, provider: ModelProvider) -> Extraction:
    fields = extract_by_rules(kind, parsed.pages)
    # Only gaps, only permitted fields, and never a document that contains prices.
    gaps = [
        f for f in fields if f.required and f.status == "MISSING" and RULES[f.name].model_allowed
    ]
    if not gaps or KINDS[kind].commercial:
        return Extraction(fields=fields)
    request = FieldRequest(
        client_id=client_id,
        fields={f.name: RULES[f.name].meaning for f in gaps},
        # The parser removed bank details already. This repeats it at the last exit.
        pages={
            p.page: "\n".join(remove_bank_details(p.text.splitlines())[0]) for p in parsed.pages
        },
    )
    try:
        answers = await provider.find_fields(request)
    except ModelError as exc:
        logger.warning("model not available (%s); continuing with the rules only", exc)
        return Extraction(fields=fields, model_used=True, model_failed=True)
    pages = {p.page: p for p in parsed.pages}
    found: dict[str, list[Found]] = {}
    for answer in answers:
        page = pages.get(answer.page)
        quote = _located(answer.text, page) if page else None
        if answer.field in request.fields and quote:  # Not on the page means not accepted.
            found.setdefault(answer.field, []).append(Found(answer.text, answer.page, quote))
    fields = [
        _choose(f.name, f.required, found[f.name], "MODEL") if f.name in found else f
        for f in fields
    ]
    return Extraction(fields=fields, model_used=True)


# --- Checks that depend on today and on the approved record, so they are never cached


class Issue(BaseModel):
    code: str
    field: str | None = None
    message: str


def _value(fields: list[ExtractedField], name: str) -> Any:
    return next((f.value for f in fields if f.name == name and f.status == "VALID"), None)


def find_issues(
    fields: list[ExtractedField], known: dict[str, Any], source: str, today: date
) -> list[Issue]:
    issues = [
        Issue(
            code="INCOMPLETE" if f.status == "MISSING" else f.status,
            field=f.name,
            message=f.note or "The document does not state this.",
        )
        for f in fields
        if f.status != "VALID" and (f.required or f.status != "MISSING")
    ]
    issued, expires = _value(fields, "issue_date"), _value(fields, "expiry_date")
    if expires and date.fromisoformat(expires) < today:
        message = f"The document expired on {expires}."
        issues.append(Issue(code="EXPIRED", field="expiry_date", message=message))
    if issued and expires and expires < issued:
        message = "The expiry date is before the issue date."
        issues.append(Issue(code="CONFLICT", field="expiry_date", message=message))
    lines, total = _value(fields, "quoted_lines"), _value(fields, "quoted_total")
    if lines and total:
        added = sum(Decimal(x["quantity"]) * Decimal(x["unit_price"]) for x in lines)
        if abs(added - Decimal(total)) > Decimal("0.01") * len(lines):
            message = f"The lines add up to {added:.2f}, but the total says {total}."
            issues.append(Issue(code="CONFLICT", field="quoted_total", message=message))
    for name, key, same in (
        ("supplier_name", "legal_name", normalise_name),
        ("registration_number", "registration_number", reference_key),
        ("country", "country", str.casefold),
    ):
        mine, theirs = _value(fields, name), known.get(key)
        if mine and theirs and same(mine) != same(theirs):
            message = f"The {source} says '{theirs}'. It was not changed."
            issues.append(Issue(code="DIFFERS_FROM_RECORD", field=name, message=message))
    return issues
