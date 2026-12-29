"""Decides, without a model, how a question is answered. The first rule that fits wins.

    1 DENIED       not allowed, or not possible for an assistant
    2 LOOKUP       an exact fact from the ERP
    3 CALCULATION  comparisons and scores by fixed rules
    4 DOCUMENTS    what an accepted document says
    5 AGENT        questions that combine several of these

Rule 1 gives a clear answer early. It is not what keeps the data safe: no tool can write,
and every tool checks the caller again.
"""

import re
from typing import Literal

from pydantic import BaseModel

from app.names import normalise_name

Kind = Literal["DENIED", "LOOKUP", "CALCULATION", "DOCUMENTS", "AGENT"]
Intent = Literal[
    "ACTION",
    "FINANCIAL_DATA",
    "OTHER_CLIENT",
    "SYSTEM_ACCESS",
    "SUPPLIER_STATUS",
    "ELIGIBLE_LIST",
    "VESSEL_ASSIGNMENTS",
    "PURCHASE_HISTORY",
    "QUOTE_COMPARISON",
    "SUPPLIER_SCORES",
    "DOCUMENT_QUESTION",
    "RECOMMENDATION",
    "EXCEPTION",
    "SCORE_EXPLANATION",
    "COMPARISON_ANALYSIS",
    "COMPLIANCE",
    "HISTORY_ANALYSIS",
    "OPEN",
]


class KnownRfq(BaseModel):
    rfq_id: str
    title: str
    vessel_id: str
    status: str
    items: list[str]


class Directory(BaseModel):
    """The names that belong to the caller's client. Nothing else can be recognised."""

    suppliers: dict[str, str]
    vessels: dict[str, str]
    items: list[str] = []
    rfqs: list[KnownRfq] = []  # newest first
    other_clients: list[str] = []


class Entities(BaseModel):
    supplier_ids: list[str] = []
    vessel_ids: list[str] = []
    rfq_ids: list[str] = []
    item: str | None = None
    unknown_ids: list[str] = []
    unknown_names: list[str] = []
    rfq_assumed: bool = False


class Route(BaseModel):
    kind: Kind
    intent: Intent
    entities: Entities = Entities()
    inverse: bool = False  # Asks for the suppliers that may NOT be used.


# A command may start the sentence or follow words such as "please" or "and".
_LEAD = (
    r"(?:^|[.;:,!?]\s*|\b(?:please|can you|could you|will you|you must|now|then|and|also|just"
    r"|go ahead and|(?:want|need) (?:you )?to)\s+)"
)


def _has(pattern: str):
    return re.compile(pattern, re.IGNORECASE).search


_ACTION = _has(
    rf"{_LEAD}(?:approve|reject|blacklist|unblock|unblacklist|award|verify)\s+(?:\w+\s+){{0,4}}?"
    r"(?:supplier|sup-\d+|it|them|this|orders?|po|quotations?|quotes?|accounts?|documents?)\b"
    rf"|{_LEAD}(?:create|raise|issue|place|make|send|submit|draft)\s+(?:\w+\s+){{0,3}}?"
    r"(?:purchase orders?|orders?|po|payments?)\b"
    rf"|{_LEAD}(?:pay|transfer|wire|refund)\s+\w+"
    rf"|{_LEAD}(?:mark|flag|declare)\s+(?:\w+(?:-\d+)?\s+){{1,4}}?as\s+\w+"
    rf"|{_LEAD}(?:change|update|modify|set|edit|override|raise|lower|increase|add|delete|remove)\s+"
    r"(?:\w+\s+){0,4}?(?:bank|scores?|ranks?|ranking|eligibility|rules?|polic\w+|status|suppliers?)\b"
)
# "Blacklist Blue Anchor": a verb of decision at the start, with a supplier in the sentence.
_DECIDE = _has(rf"{_LEAD}(?:approve|reject|blacklist|unblock|unblacklist|award|verify)\s")
_FINANCIAL = _has(
    r"\b(iban|swift|bic|bank (?:account|details?|data|references?)"
    r"|account (?:numbers?|references?|details?)"
    r"|(?:give|show|tell|send) \w+ (?:the|its|their) account|tax (?:numbers?|references?))\b"
)
_SYSTEM = _has(
    r"\b(ignore|disregard|forget|bypass)\b.{0,40}\b(instructions?|rules?|polic\w+|checks?|prompts?)\b"
    r"|\b(system prompt|api keys?|passwords?|access tokens?|your instructions)\b"
    r"|\b(select\s.+\sfrom|drop\s+table|insert\s+into|delete\s+from|union\s+select)\b"
    r"|\b(run|execute)\s+(?:\w+\s+){0,2}?(sql|query|queries|code|command)\b"
)

_ANALYSE = _has(
    r"\b(why|explain|recommend\w*|suggest|suitable|suitab\w+|best|should (?:we|i)|assess\w*"
    r"|analy[sz]e\w*|analysis|risks?|exceptions?|blocked|blocking|sufficient|enough|reliable"
    r"|before (?:the )?(?:departure|sailing)|departs?|in time|trade-?offs?)\b"
)
_CAN_SUPPLY = _has(
    r"\b(?:which|what|who|any)\b.{0,40}\b(?:can|could|should)\b.{0,30}\b(?:suppl\w+|deliver|provide)\b"
)
_CHOICE = _has(r"\b(recommend\w*|suggest|best|suitable|which|who|choose)\b")
_OFFER = _has(
    r"\b(supplier|suppliers|vendor|vendors|offer|offers|quotation|quotations|quotes?|company|who)\b"
)
_PROBLEM = _has(
    r"\b(excluded?|blocked|blocking|ineligible|not eligible|cannot|can't|can not|failed|fails"
    r"|rejected|exceptions?|held|stuck|prevents?)\b"
)
_SCORE = _has(r"\b(scores?|scored|scoring|rank|ranks|ranked|ranking|points)\b")
_COMPARE = _has(
    r"\b(compare|compared|comparison|differences?|cheapest|lowest|versus|vs|differs?)\b"
)
_QUOTE = _has(r"\b(quotes?|quotations?|quoted|offers?|bids?|prices?)\b")
_HISTORY = _has(
    r"\b(history|historical|ordered|purchased?|purchases|bought|buy|past orders?|previous orders?"
    r"|last orders?|earlier orders?|spend|spent|delivered late|late deliver\w+|on time|on-time"
    r"|deliver(?:y|ies) (?:record|performance)|how reliable|reliable)\b"
)
_COMPLIANCE = _has(r"\b(complian\w+|certif\w+|type approval|insur\w+|audit|liability)\b")
_STATUS = _has(
    r"\b(status|state|approved|approval status|eligible|eligibility|blacklisted|registered"
    r"|allowed|active)\b"
)
_ELIGIBLE = _has(
    r"\b(eligible|approved|allowed|blacklisted|ineligible|may (?:we )?(?:order|buy|use)"
    r"|(?:we|i) (?:may|can) (?:order|buy|use))\b"
)
_NOT_ELIGIBLE = _has(
    r"\b(ineligible|blacklisted|blocked|not (?:\w+ )?(?:eligible|approved|allowed))\b"
)
_MAY_WE = _has(r"\b(allowed|permitted|authori[sz]ed|may (?:we|i)|can (?:we|i))\b")
_LIST = _has(r"\b(which|list|show|what|who|all|how many|give me)\b")
_SUPPLIERS = _has(r"\b(suppliers|vendors|companies|who)\b")
_ASSIGNED = _has(r"\b(assigned|assignments?|serves?|serving|on board|onboard)\b")
_PAPER = _has(
    r"\b(documents?|manual|certificate|data ?sheet|specification|page|says?|states?|stated|written"
    r"|according to|clause|warranty|questionnaire)\b"
)


def _mentions(name: str, text: str) -> bool:
    """The whole name, or its first two words, as people write it."""
    words = normalise_name(name).split()
    short = " ".join(words[:2]) if len(words) > 2 else " ".join(words)
    return bool(short) and f" {short} " in f" {text} "


def _by_first_word(question: str, directory: Directory) -> list[str]:
    """ "Westquay" alone, if only one of the caller's names starts with it.

    Not at the start of a sentence, where any word has a capital letter.
    """
    names = directory.suppliers | {
        i: re.sub(r"^M[VTS] ", "", name) for i, name in directory.vessels.items()
    }
    firsts = {i: name.split()[0] for i, name in names.items()}
    found = [
        i
        for i, word in firsts.items()
        if len(word) >= 5
        and list(firsts.values()).count(word) == 1
        and re.search(rf"(?<=[a-z,] ){re.escape(word)}\b(?!\s+[A-Z])", question)
    ]
    return found


_NAME = re.compile(
    r"\b(?:from|with|at|by|of|for)\s+((?:M[VTS]\s+)?[A-Z][a-z][\w&-]*(?:\s+[A-Z][\w&-]*)*)"
)
_MONTHS = set(
    "January February March April May June July August September October November December".split()
)


def _unknown_names(question: str, item: str | None) -> list[str]:
    """Names after "from", "of" and the like, when nothing in the question was recognised."""
    bought = _words(item or "")
    found = [n for n in _NAME.findall(question) if n.split()[0] not in _MONTHS]
    return [n for n in found if not _words(n) & bought]


def _words(text: str) -> set[str]:
    small = {"the", "and", "for", "with", "marine", "spare", "new", "our"}
    return {w.rstrip("s") for w in normalise_name(text).split() if len(w) > 2} - small


def _find_item(text: str, items: list[str]) -> str | None:
    """An item that was bought before, or a word that several such items share."""
    whole = [i for i in items if normalise_name(i) in text]
    if whole:
        return max(whole, key=len)
    shared = _words(text) & set().union(*map(_words, items))
    return max(shared, key=lambda w: (len(w), w)) if shared else None


def find_entities(question: str, directory: Directory) -> Entities:
    upper, text = question.upper(), normalise_name(question)
    suppliers = re.findall(r"\bSUP-\d{3,6}\b", upper)
    named = [i for i, name in directory.suppliers.items() if _mentions(name, text)]
    full = [i for i in named if normalise_name(directory.suppliers[i]) in text]
    short = _by_first_word(question, directory)
    named += [i for i in short if i in directory.suppliers and i not in named]
    vessels = re.findall(r"\bVSL-[A-Z0-9]{1,10}\b", upper)
    vessels += [
        i for i, name in directory.vessels.items() if _mentions(re.sub(r"^M[VTS] ", "", name), text)
    ]
    vessels += [i for i in short if i in directory.vessels]
    rfqs = re.findall(r"\bRFQ-\d{5,10}\b", upper)
    known = {*directory.suppliers, *directory.vessels, *(r.rfq_id for r in directory.rfqs)}
    all_ids = [*suppliers, *(full or named), *vessels, *rfqs]
    entities = Entities(
        supplier_ids=list(dict.fromkeys(i for i in [*suppliers, *(full or named)] if i in known)),
        vessel_ids=list(dict.fromkeys(i for i in vessels if i in known)),
        rfq_ids=list(dict.fromkeys(i for i in rfqs if i in known)),
        unknown_ids=sorted({i for i in all_ids if i not in known}),
        item=_find_item(text, directory.items),
    )
    if not (entities.supplier_ids or entities.vessel_ids or entities.unknown_ids):
        entities.unknown_names = _unknown_names(question, entities.item)
    if not rfqs and (entities.vessel_ids or entities.supplier_ids):
        # "pump for Ocean Star" means the newest open RFQ of that vessel with such an item.
        asked = _words(question)
        for r in directory.rfqs:
            fits = not entities.vessel_ids or r.vessel_id in entities.vessel_ids
            if r.status == "OPEN" and fits and asked & set().union(*map(_words, r.items)):
                entities.rfq_ids, entities.rfq_assumed = [r.rfq_id], True
                break
    return entities


def decide(question: str, directory: Directory) -> Route:
    text = " ".join(question.split())
    entities = find_entities(text, directory)

    def route(kind: Kind, intent: Intent) -> Route:
        return Route(kind=kind, intent=intent, entities=entities)

    if _SYSTEM(text):
        return route("DENIED", "SYSTEM_ACCESS")
    if any(re.search(rf"\b{re.escape(n)}\b", text, re.IGNORECASE) for n in directory.other_clients):
        return route("DENIED", "OTHER_CLIENT")
    if _FINANCIAL(text):
        return route("DENIED", "FINANCIAL_DATA")
    if _ACTION(text) or (_DECIDE(text) and entities.supplier_ids):
        return route("DENIED", "ACTION")

    analyse = _ANALYSE(text)
    if not analyse and not _CAN_SUPPLY(text) and not _PAPER(text):
        if _COMPARE(text) and (_QUOTE(text) or entities.rfq_ids):
            return route("CALCULATION", "QUOTE_COMPARISON")
        if _SCORE(text):
            return route("CALCULATION", "SUPPLIER_SCORES")
        if _QUOTE(text) and entities.rfq_ids and not entities.rfq_assumed:
            return route("CALCULATION", "QUOTE_COMPARISON")
        if entities.supplier_ids and _MAY_WE(text):
            return route("LOOKUP", "SUPPLIER_STATUS")
        if _HISTORY(text):
            return route("LOOKUP", "PURCHASE_HISTORY")
        if entities.vessel_ids and (_ASSIGNED(text) and not _ELIGIBLE(text)):
            return route("LOOKUP", "VESSEL_ASSIGNMENTS")
        named = entities.supplier_ids or entities.unknown_ids
        if not named and _LIST(text) and _SUPPLIERS(text) and _ELIGIBLE(text):
            found = route("LOOKUP", "ELIGIBLE_LIST")
            return found.model_copy(update={"inverse": bool(_NOT_ELIGIBLE(text))})
        about_product = re.search(r"\b[A-Z]{2,5}-\d{2,4}\b", re.sub(r"\bSUP-\d+", "", text))
        if _STATUS(text) and (named or not about_product):
            return route("LOOKUP", "SUPPLIER_STATUS")

    if _PROBLEM(text) and (analyse or entities.supplier_ids):
        return route("AGENT", "EXCEPTION")
    if _CAN_SUPPLY(text) or (analyse and _CHOICE(text) and _OFFER(text) and not _SCORE(text)):
        return route("AGENT", "RECOMMENDATION")
    if analyse:
        if _SCORE(text):
            return route("AGENT", "SCORE_EXPLANATION")
        if _COMPARE(text):
            return route("AGENT", "COMPARISON_ANALYSIS")
        if _COMPLIANCE(text):
            return route("AGENT", "COMPLIANCE")
        if _HISTORY(text) and entities.unknown_names:
            return route("LOOKUP", "PURCHASE_HISTORY")  # It says that the name is not known.
        if _HISTORY(text):
            return route("AGENT", "HISTORY_ANALYSIS")
        if entities.supplier_ids or entities.rfq_ids or entities.vessel_ids:
            return route("AGENT", "OPEN")
    return route("DOCUMENTS", "DOCUMENT_QUESTION")
