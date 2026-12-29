"""P2 without services: parsing, extraction, the model gateway, names and scoring."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import TESSDATA, make_settings, offline_model

from app import extraction
from app.config import REPO_ROOT, Settings
from app.duplicates import compare, pair_id
from app.extraction import Unreadable, extract, find_issues, read_amount, read_date
from app.model_gateway import ClaudeProvider, FieldAnswer, FieldRequest, ModelError, ModelGateway
from app.names import normalise_name
from app.parsing import REMOVED, Page, Parsed, ParseError, file_type, parse, remove_bank_details
from app.samples import build_samples, certificate, render
from app.scoring import (
    Offer,
    Policy,
    Source,
    add_up,
    check_technical,
    load_policy,
    price_problems,
    score_compliance,
    score_price,
    score_records,
    score_technical,
)

TODAY = date(2026, 12, 29)
FOLDER = REPO_ROOT / "data" / "supplier-documents"
SAMPLES = json.loads((FOLDER / "manifest.json").read_text("utf-8"))
needs_ocr = pytest.mark.skipif(
    not (TESSDATA / "eng.traineddata").is_file(), reason="no OCR data; run scripts/test.ps1"
)


@pytest.fixture(scope="module")
def parsed():
    """Every sample, read by the real parser process."""
    settings = make_settings()
    wanted = [s for s in SAMPLES if not s["scanned"] or (TESSDATA / "eng.traineddata").is_file()]

    def read(sample):
        return sample["file"], parse((FOLDER / sample["file"]).read_bytes(), settings)

    with ThreadPoolExecutor(3) as pool:
        return dict(pool.map(read, wanted))


def fields_of(kind, document, provider=None):
    result = asyncio.run(extract("northstar", kind, document, provider or offline_model()))
    return {f.name: f for f in result.fields}


def issues_of(fields, known=None):
    found = find_issues(list(fields.values()), known or {}, "registry", TODAY)
    return {(i.code, i.field) for i in found}


def one_page(*lines):
    return Parsed(method="TEXT", pages=[Page(page=1, method="TEXT", text="\n".join(lines))])


# --- Parsing


def test_committed_samples_match_the_generator():
    for sample, built in zip(SAMPLES, build_samples(), strict=True):
        content = render(built.pop("blocks"), built["scanned"])
        assert content == (FOLDER / sample["file"]).read_bytes(), sample["file"]
        assert sample | json.loads(json.dumps(built)) == sample


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: s["file"])
def test_every_sample_gives_its_expected_values(sample, parsed):
    if sample["file"] not in parsed:
        pytest.skip("no OCR data")
    document = parsed[sample["file"]]
    assert document.method == ("OCR" if sample["scanned"] else "TEXT")
    fields = fields_of(sample["kind"], document)
    assert {k: fields[k].value for k in sample["expected"]} == sample["expected"]
    for field in fields.values():
        if field.status == "VALID":  # Every value names the page and line it came from.
            assert field.quote and 1 <= field.page <= len(document.pages)


def test_page_numbers_headings_and_tables_are_kept(parsed):
    document = parsed["09-quotation-001.pdf"]
    assert [p.page for p in document.pages] == [1, 2]
    assert "Commercial terms" in document.pages[1].headings
    assert document.pages[0].tables[0].rows[0] == ["Item", "Quantity", "Unit", "Unit price"]
    fields = fields_of("QUOTATION", document)
    assert (fields["quoted_lines"].page, fields["delivery_terms"].page) == (1, 2)


def test_bank_details_are_removed_while_reading(parsed):
    document = parsed["01-registration-form.pdf"]
    assert document.bank_lines_removed == 3
    text = document.model_dump_json()
    assert REMOVED in text
    assert not any(secret in text for secret in ("XX00", "FICT-BANK", "Fictional Harbour Bank"))


@pytest.mark.parametrize(
    ("lines", "kept"),
    [
        (["IBAN", "XX00 1234", "Scope: Pumps"], [REMOVED, REMOVED, "Scope: Pumps"]),
        (["Pay to DE89 3704 0044 0532 0130 00 please"], [REMOVED]),
        (["Account no: 12345678"], [REMOVED]),
        (
            ["Telephone: +65 5550 0101", "FICT-QM-1001"],
            ["Telephone: +65 5550 0101", "FICT-QM-1001"],
        ),
    ],
)
def test_bank_lines_are_recognised(lines, kept):
    assert remove_bank_details(lines)[0] == kept


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("15-corrupted.pdf", "CORRUPT"),
        pytest.param("17-unreadable-scan.pdf", "UNREADABLE_SCAN", marks=needs_ocr),
    ],
)
def test_unreadable_files_give_a_clear_reason(name, code):
    with pytest.raises(ParseError) as error:
        parse((FOLDER / name).read_bytes(), make_settings())
    assert error.value.code == code


def test_limits_and_missing_ocr_give_a_clear_reason():
    import pymupdf

    locked = pymupdf.open("pdf", render(certificate("Any Co"))).tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="secret"
    )
    text, scan = render(certificate("Any Co")), (FOLDER / SAMPLES[2]["file"]).read_bytes()
    cases = [
        (locked, {}, "PASSWORD_PROTECTED"),
        ((FOLDER / SAMPLES[0]["file"]).read_bytes(), {"max_pages": 1}, "TOO_MANY_PAGES"),
        (scan, {"tessdata_dir": None}, "OCR_UNAVAILABLE"),
        (render([("page", None)]), {}, "NO_TEXT"),
        (text, {"parse_timeout_seconds": 0.01}, "TOOK_TOO_LONG"),
    ]

    def code(case):
        with pytest.raises(ParseError) as error:
            parse(case[0], make_settings(**case[1]))
        return error.value.code

    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(code, cases)) == [c[2] for c in cases]


@needs_ocr
def test_a_photo_is_read_with_ocr():
    import pymupdf

    page = pymupdf.open("pdf", render(certificate("Photo Marine Ltd")))[0]
    photo = page.get_pixmap(dpi=150).tobytes("png")
    assert file_type(photo) == "png"
    document = parse(photo, make_settings())
    assert document.method == "OCR"
    assert fields_of("QUALITY_CERTIFICATE", document)["supplier_name"].value == "Photo Marine Ltd"


# --- Reading values


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("30 June 2031", "2031-06-30"),
        ("June 30, 2031", "2031-06-30"),
        ("30/06/2031", "2031-06-30"),
        ("1st July 2026", "2026-07-01"),
        ("2031-06-30", "2031-06-30"),
    ],
)
def test_dates(raw, value):
    assert read_date(raw) == value


@pytest.mark.parametrize(
    ("read", "raw", "status"),
    [
        (read_date, "03/04/2031", "AMBIGUOUS"),
        (read_date, "31 February 2031", "INVALID"),
        (read_date, "soon", "INVALID"),
        (read_amount, "1.250", "AMBIGUOUS"),
        (read_amount, "-5", "INVALID"),
        (extraction.read_currency, "$ 100", "AMBIGUOUS"),
        (extraction.read_days, "14", "AMBIGUOUS"),
        (extraction.read_terms, "Free delivery", "INVALID"),
    ],
)
def test_unclear_values_are_never_guessed(read, raw, status):
    with pytest.raises(Unreadable) as error:
        read(raw)
    assert error.value.status == status


def test_amounts():
    assert [read_amount(a) for a in ("USD 3,700.00", "1.250,50 EUR", "99")] == [
        "3700.00",
        "1250.50",
        "99",
    ]


# --- Issues


def test_missing_ambiguous_conflicting_and_expired_information_is_flagged(parsed):
    def found(name):
        sample = next(s for s in SAMPLES if s["file"] == name)
        return issues_of(fields_of(sample["kind"], parsed[name]), {"legal_name": SUPPLIER})

    SUPPLIER = "Harbour Crest Marine Supplies Ltd"
    incomplete = found("13-incomplete-certificate.pdf")
    assert ("INCOMPLETE", "certificate_number") in incomplete
    assert ("AMBIGUOUS", "issue_date") in incomplete
    conflicting = found("12-conflicting-certificate.pdf")
    assert ("CONFLICT", "expiry_date") in conflicting
    assert ("DIFFERS_FROM_RECORD", "supplier_name") in conflicting
    assert ("EXPIRED", "expiry_date") in found("11-expired-certificate.pdf")
    assert found("02-quality-certificate.pdf") == set()


def test_a_total_that_does_not_add_up_is_flagged(parsed):
    fields = fields_of("QUOTATION", parsed["09-quotation-001.pdf"])
    assert issues_of(fields) == set()
    fields["quoted_total"].value = "3600.00"
    assert issues_of(fields) == {("CONFLICT", "quoted_total")}


# --- The language model


class FakeModel:
    name = "fake"

    def __init__(self, *answers, error=None):
        self.answers, self.error, self.requests = answers, error, []

    async def find_fields(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return [FieldAnswer(field=f, page=p, text=t) for f, p, t in self.answers]


SENTENCE = "This certificate was awarded by the Fictional Elbe Assurance Office."


def test_model_fills_only_a_gap_and_only_with_words_from_the_page(parsed):
    document = parsed["13-incomplete-certificate.pdf"]
    model = FakeModel(
        ("issuing_organization", 1, "Fictional Elbe Assurance Office"),
        ("certificate_number", 1, "FICT-QM-9999"),  # invented
        ("supplier_name", 1, "Another Company"),  # not asked for
        ("issuing_organization", 7, "Fictional Elbe Assurance Office"),  # no such page
    )
    fields = fields_of("QUALITY_CERTIFICATE", document, model)
    issuer = fields["issuing_organization"]
    assert (issuer.value, issuer.method) == ("Fictional Elbe Assurance Office", "MODEL")
    assert (issuer.page, issuer.quote) == (1, SENTENCE)
    assert fields["certificate_number"].status == "MISSING"
    assert fields["supplier_name"].method == "RULE"
    # The unclear date goes to a person, not to the model.
    assert set(model.requests[0].fields) == {"issuing_organization", "certificate_number"}


def test_model_never_receives_bank_details_or_prices():
    model = FakeModel()
    lines = ("Legal name: Any Co", "IBAN: XX00 FICT 0000 1234 5678 90", "Bank: Secret Bank")
    fields_of("REGISTRATION", one_page(*lines), model)
    sent = model.requests[0].model_dump_json()
    assert "Any Co" in sent
    assert "5678" not in sent and "Secret Bank" not in sent
    fields_of("QUOTATION", one_page("Total price: USD 10.00"), model)
    assert len(model.requests) == 1  # A document with prices is never sent.


def test_model_is_not_called_when_the_rules_found_everything(parsed):
    model = FakeModel()
    fields_of("QUALITY_CERTIFICATE", parsed["02-quality-certificate.pdf"], model)
    assert model.requests == []


def test_model_failure_falls_back_to_the_rules():
    document = one_page("Legal name: Any Co", "Country: Japan")
    model = FakeModel(error=ModelError("down"))
    result = asyncio.run(extract("northstar", "REGISTRATION", document, model))
    fields = {f.name: f for f in result.fields}
    assert result.model_failed
    assert fields["country"].value == "Japan"
    assert fields["registration_number"].status == "MISSING"


class FakeClaude:
    """A local stand-in for the Claude API. It checks our side of the call only."""

    def __init__(self, status=200, stop_reason="end_turn", text='{"answers": []}'):
        self.requests = []
        body = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        if status != 200:
            body = {"type": "error", "error": {"type": "api_error", "message": "test"}}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                content = self.rfile.read(int(self.headers["content-length"]))
                outer.requests.append((dict(self.headers), json.loads(content)))
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def ask(self, close=False):
        port = self.server.server_port
        if close:
            self.stop()
        settings = make_settings(
            model_provider="claude", anthropic_api_key="not-a-key", model_timeout_seconds=5
        )
        provider = ClaudeProvider(settings, base_url=f"http://127.0.0.1:{port}")
        gateway = ModelGateway(provider, settings)
        request = FieldRequest(client_id="northstar", fields={"country": "x"}, pages={1: "Japan"})
        try:
            return asyncio.run(gateway.find_fields(request))
        finally:
            if not close:
                self.stop()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def test_claude_request_has_the_expected_shape():
    api = FakeClaude(text='{"answers": [{"field": "country", "page": 1, "text": "Japan"}]}')
    assert api.ask() == [FieldAnswer(field="country", page=1, text="Japan")]
    _, body = api.requests[0]
    assert body["model"] == "claude-opus-5-6"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "northstar" not in json.dumps(body)  # The client's name stays here.
    assert "tools" not in body  # The model can answer, but it cannot act.


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 400},
        {"stop_reason": "refusal"},
        {"stop_reason": "schema_enforcement_failed", "text": '{"answ'},
        {"stop_reason": "max_tokens", "text": '{"answers": ['},
    ],
)
def test_unusable_claude_answers_become_one_error(answer):
    with pytest.raises(ModelError):
        FakeClaude(**answer).ask()


def test_unreachable_claude_becomes_the_same_error():
    with pytest.raises(ModelError, match="no connection"):
        FakeClaude().ask(close=True)


# --- Duplicates


def test_names_are_compared_without_legal_forms_accents_and_punctuation():
    names = ("Müller & Söhne GmbH", "MULLER AND SOHNE", "Muller and Sohne, Ltd. (fictional)")
    assert {normalise_name(n) for n in names} == {"muller and sohne"}
    assert normalise_name("Tidewater B.V.") == "tidewater"
    assert normalise_name("AB Co Ltd") == "ab co ltd"  # Never reduced to nothing.


A = {"legal_name": "Harbour Crest Marine Supplies Ltd", "country": "Singapore"}


@pytest.mark.parametrize(
    ("other", "limits", "expected"),
    [
        ({"legal_name": "Harbor Crest Marine Supply Limited"}, {}, "POTENTIAL_DUPLICATE"),
        ({"legal_name": "Harbour Crest Marine Supplies"}, {}, "POTENTIAL_DUPLICATE"),
        ({"legal_name": "Coral Bay Lubricants Pte"}, {}, "NO_MATCH"),
        # The same likeness counts for less across countries, and the limits can be changed.
        (
            {"legal_name": "Harbor Crest Marine Supply Limited", "country": "Panama"},
            {},
            "NO_MATCH",
        ),
        (
            {"legal_name": "Harbor Crest Marine Supply Limited"},
            {"duplicate_name_threshold": 95},
            "NO_MATCH",
        ),
        (
            {"legal_name": "Entirely Different Co", "registration_number": "sg 12-34"},
            {},
            "EXACT_MATCH",
        ),
    ],
)
def test_duplicate_classification(other, limits, expected):
    known = A | {"registration_number": "SG-1234"}
    other = {"country": "Singapore"} | other
    assert compare(known, other, make_settings(**limits)).classification == expected


def test_missing_identifiers_never_match():
    nothing = {"registration_number": None, "tax_reference": None}
    other = {"legal_name": "Coral Bay", "country": None}
    assert compare(A | nothing, other | nothing, make_settings()).classification == "NO_MATCH"


def test_pairs_have_one_id():
    assert pair_id("SUP-1000", "SUP-999") == pair_id("SUP-999", "SUP-1000") == "SUP-999:SUP-1000"


# --- Scoring

POLICY = load_policy(Settings.model_fields["scoring_policy_file"].default)
DOC = Source(type="DOCUMENT", id="DOC-1", page=2)


def need(name="Maximum pressure", operator="MIN", value="16", unit="bar", mandatory=True):
    return {
        "name": name,
        "operator": operator,
        "value": value,
        "unit": unit,
        "mandatory": mandatory,
    }


def spec(value, name="Maximum pressure"):
    return {"name": name, "value": value, "source": DOC}


@pytest.mark.parametrize(
    ("requirement", "specs", "met"),
    [
        (need(), [spec("16 bar")], True),
        (need(), [spec("12 bar")], False),
        (need(), [spec("1600 kPa")], None),  # Units are never converted by guessing.
        (need(), [spec("high")], None),
        (need(), [], None),
        (need(), [spec("16 bar"), spec("12 bar")], None),
        (need(operator="MAX"), [spec("20 bar")], False),
        (need("Material", "EQUALS", "Bronze", None), [spec("bronze", "Material")], True),
    ],
)
def test_technical_requirements(requirement, specs, met):
    assert check_technical(requirement, specs).met is met


def offer(supplier="A", total="100", currency="USD", terms="DAP", lines=True, differs=False):
    return Offer(
        supplier_id=supplier,
        currency=currency,
        total=Decimal(total),
        delivery_terms=terms,
        lines_match=lines,
        differs=differs,
        sources=[DOC],
    )


@pytest.mark.parametrize(
    ("other", "reason"),
    [
        ({"currency": "EUR"}, "Quoted in EUR"),
        ({"lines": False}, "Items, quantities or units"),
        ({"terms": "EXW"}, "Delivery terms"),
        ({"terms": None}, "Delivery terms"),
        ({"differs": True}, "different prices"),
    ],
)
def test_only_like_prices_are_compared(other, reason):
    problems = price_problems([offer(), offer("B", **other)], "USD", "DAP")
    assert set(problems) == {"B"} and reason in problems["B"]


def test_without_agreed_terms_all_offers_must_state_the_same():
    assert price_problems([offer(), offer("B")], "USD", None) == {}
    assert set(price_problems([offer(), offer("B", terms="EXW")], "USD", None)) == {"A", "B"}


def records(on_time, late, quantity=10, accepted=9):
    made = {"promised_on": date(2026, 5, 1), "quantity": quantity, "accepted_quantity": accepted}
    return [made | {"delivered_on": date(2026, 5, 1)}] * on_time + [
        made | {"delivered_on": date(2026, 5, 2)}
    ] * late


def full_score(total="125"):
    technical = [
        check_technical(need(), [spec("16 bar")]),
        check_technical(
            need("Flow rate", unit="m3/h", mandatory=False), [spec("10 m3/h", "Flow rate")]
        ),
    ]
    evidence = {"kind": "QUALITY_CERTIFICATE", "certificate_type": "Quality management"}
    return [
        score_technical(POLICY, technical),
        score_price(POLICY, offer(total=total), Decimal("100"), None),
        *score_records(POLICY, "A", records(3, 1)),
        score_compliance(POLICY, [evidence | {"source": DOC}]),
    ]


def test_every_component_follows_the_documented_formula():
    components = full_score()
    scores = {c.component: (c.score, c.points) for c in components}
    assert scores == {
        "technical": (Decimal("50.00"), Decimal("15.00")),  # 1 of 2 requirements
        "price": (Decimal("80.00"), Decimal("20.00")),  # 100 / 125
        "delivery": (Decimal("75.00"), Decimal("15.00")),  # 3 of 4 on time
        "history": (Decimal("90.00"), Decimal("13.50")),  # 36 of 40 accepted
        "compliance": (Decimal("25.00"), Decimal("2.50")),  # 1 of 4 kinds
    }
    result = add_up(POLICY, components)
    assert (result.total, result.status) == (Decimal("66.00"), "COMPLETE")
    assert all(c.sources and c.explanation for c in components)
    assert {c.basis for c in components} == {"DOCUMENTED", "QUOTED", "OBSERVED"}
    assert full_score() == components


@pytest.mark.parametrize("policy_word", ["HUMAN_REVIEW", "INCOMPLETE"])
def test_missing_evidence_gives_no_total(policy_word):
    policy = POLICY.model_copy(update={"on_missing_data": policy_word})
    few = score_records(policy, "A", records(2, 0))
    assert [c.score for c in few] == [None, None]
    result = add_up(policy, [*full_score()[:2], *few, full_score()[4]])
    assert (result.status, result.total) == (policy_word, None)
    assert result.missing == ["delivery", "history"]


def test_only_the_latest_deliveries_count():
    policy = POLICY.model_copy(update={"latest_records": 4})
    assert score_records(policy, "A", records(4, 6))[0].score == 100


def test_policy_weights_match_the_brief_and_must_add_up():
    weights = {"technical": 30, "price": 25, "delivery": 20, "history": 15, "compliance": 10}
    assert POLICY.weights == weights
    with pytest.raises(ValueError, match="add up to 100"):
        Policy(**POLICY.model_dump() | {"weights": weights | {"price": 26}})
