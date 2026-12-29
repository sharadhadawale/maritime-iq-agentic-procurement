"""Longer synthetic documents and questions for retrieval: python -m app.knowledge_samples <folder>

Two pump manuals are similar on purpose, so that a search can confuse them. Each question
names the words that a correct passage must contain. `None` means that no document says it.
"""

import json
import sys
import textwrap
from pathlib import Path

from app.samples import S1, S2, S4, Block, render


def prose(*paragraphs: str) -> list[Block]:
    return [("prose", line) for p in paragraphs for line in textwrap.wrap(p, 105)]


def pump_manual(supplier: str, product: str, warranty: str, specs, v: dict[str, str]):
    return [
        ("title", "Equipment Technical Specification"),
        ("pairs", {"Supplier": supplier, "Product": product, "Warranty": warranty}),
        ("heading", "Technical specifications"),
        ("table", [("Specification", "Value"), *specs]),
        ("heading", "Intended use"),
        *prose(v["use"]),
        ("page", None),
        ("heading", "Installation"),
        *prose(
            f"Mount the pump on a rigid foundation above the bilge. The {v['mount']} bolts are "
            f"tightened to {v['torque']} in a crosswise order.",
            "Leave free space on the coupling side so that the rotor can be removed without "
            "moving the motor. Support the pipes separately. The casing must not carry their "
            "weight, because this moves the shaft out of line and wears the bearings.",
            f"The suction pipe needs a strainer with a mesh of {v['mesh']}. A smaller mesh blocks "
            "quickly in coastal water, and a larger one lets shells reach the impeller.",
        ),
        ("heading", "Commissioning"),
        *prose(
            "Fill the casing and vent it before the first start. Running dry destroys the "
            "mechanical seal within seconds.",
            f"Start against a closed discharge valve and open it slowly. After {v['run_in']} of "
            "running, stop the pump, check the alignment and tighten the bolts again.",
            "Record the suction pressure, the discharge pressure and the motor current. These "
            "values are the reference for every later inspection.",
        ),
        ("heading", "Maintenance"),
        *prose(
            f"Replace the mechanical seal every {v['seal']} of operation, or when more than ten "
            "drops a minute leak from it. Always fit both halves of a new seal.",
            f"Grease the bearings every {v['grease']} with lithium grease. Too much grease raises "
            "the bearing temperature and is as harmful as too little.",
            f"Open the casing once a year and measure the impeller clearance. Replace the wear "
            f"ring when the clearance exceeds {v['clearance']}.",
            "In fresh water zones check the zinc anodes at every dry docking. In sea water check "
            "them every six months, because a missing anode leads to pitting of the casing.",
        ),
        ("heading", "Fault finding"),
        *prose(
            "Low flow usually has one of three causes: a blocked strainer, air in the suction "
            "pipe or a worn impeller. Clean the strainer first, since this needs no tools.",
            f"Vibration above {v['vibration']} means that the pump must be stopped. Check the "
            "alignment and the foundation bolts, then look for damage to the impeller.",
            "An overloaded motor points to a discharge valve that is open too far, or to a "
            "liquid that is heavier than sea water.",
        ),
        ("page", None),
        ("heading", "Spare parts and service"),
        *prose(
            f"The recommended set for two years holds {v['spares']}. The set is ordered under "
            f"part number {v['part']}.",
            f"Service engineers are based in {v['base']}. They reach a vessel in port within "
            f"{v['response']} of a call.",
            "The warranty ends when parts of another make are fitted, or when the running hours "
            "are not recorded.",
        ),
    ]


def build() -> list[dict]:
    pump_1 = pump_manual(
        S1,
        "Marine water pump CWP-120",
        "24 months",
        [("Flow rate", "120 m3/h"), ("Maximum pressure", "16 bar"), ("Material", "Bronze")],
        {
            "use": "The CWP-120 circulates sea water through the main engine coolers. The bronze "
            "casing and the duplex steel shaft resist sea water up to 45 C. The pump is not "
            "suitable for fuel, oil or drinking water.",
            "mount": "M16 foundation",
            "torque": "210 Nm",
            "mesh": "3 mm",
            "run_in": "eight hours",
            "seal": "8,000 hours",
            "grease": "2,000 hours",
            "clearance": "0.9 mm",
            "vibration": "7.1 mm/s",
            "spares": "two mechanical seals, one wear ring and one bearing kit",
            "part": "FICT-CWP-KIT-2",
            "base": "Singapore and Rotterdam",
            "response": "48 hours",
        },
    )
    pump_2 = pump_manual(
        S2,
        "Marine water pump BAP-115",
        "18 months",
        [("Flow rate", "115 m3/h"), ("Maximum pressure", "12 bar"), ("Material", "Cast iron")],
        {
            "use": "The BAP-115 is made for fresh water cooling circuits and for harbour duty. The "
            "cast iron casing may carry sea water for short periods only, and must be flushed "
            "with fresh water afterwards.",
            "mount": "M12 foundation",
            "torque": "85 Nm",
            "mesh": "5 mm",
            "run_in": "four hours",
            "seal": "5,000 hours",
            "grease": "1,500 hours",
            "clearance": "1.2 mm",
            "vibration": "4.5 mm/s",
            "spares": "three mechanical seals and one coupling insert",
            "part": "FICT-BAP-KIT-1",
            "base": "Hamburg",
            "response": "five days",
        },
    )
    approval = [
        ("title", "Marine Type Approval Certificate"),
        (
            "pairs",
            {
                "Certificate holder": S1,
                "Certificate type": "Marine type approval",
                "Certificate number": "FICT-MTA-7120",
                "Issued by": "Fictional Classification Society",
                "Issue date": "1 August 2026",
                "Expiry date": "31 July 2031",
            },
        ),
        ("heading", "Conditions"),
        *prose(
            "The approval covers the pump types CWP-080, CWP-100 and CWP-120 with a bronze casing "
            "for sea water cooling on board ships of any size.",
            "Each pump needs a pressure test at 1.5 times its maximum pressure before delivery. "
            "The test record travels with the pump and is shown to the surveyor on request.",
            "The approval does not cover use in areas with an explosive atmosphere.",
        ),
    ]
    insurance = [
        ("title", "Product Liability Insurance"),
        (
            "pairs",
            {
                "Company name": S4,
                "Certificate type": "Product liability",
                "Policy number": "FICT-INS-4410",
                "Issued by": "Fictional Protection Club",
                "Issue date": "2026-02-01",
                "Expiry date": "2028-01-31",
            },
        ),
        ("heading", "What is insured"),
        *prose(
            "Damage caused by delivered lubricants is covered up to USD 2,000,000 for each event. "
            "The insured company carries the first USD 10,000 itself.",
            "Delays, lost charter income and fines are not covered. Deliveries to platforms need "
            "a written extension before the goods leave the warehouse.",
        ),
    ]
    documents = [
        ("cwp-120-manual", "TECHNICAL_SPECIFICATION", "SUP-001", pump_1),
        ("bap-115-manual", "TECHNICAL_SPECIFICATION", "SUP-002", pump_2),
        ("marine-type-approval", "COMPLIANCE", "SUP-001", approval),
        ("lubricant-insurance", "COMPLIANCE", "SUP-004", insurance),
    ]
    return [
        {"file": f"{name}.pdf", "kind": kind, "supplier_id": supplier, "blocks": blocks}
        for name, kind, supplier, blocks in documents
    ]


# question, supplier filter, words that prove the right passage, file and page
QUESTIONS: list[tuple[str, str | None, str | None, str | None, int | None]] = [
    ("What flow does the CWP-120 deliver?", None, "Flow rate: 120 m3/h", "cwp-120-manual", 1),
    ("How much pressure can the BAP-115 withstand?", None, "pressure: 12 bar", "bap-115-manual", 1),
    ("Can the BAP-115 be used with sea water?", None, "short periods only", "bap-115-manual", 1),
    ("Which liquids must not go through the CWP-120?", None, "drinking water", "cwp-120-manual", 1),
    ("Tightening torque for the CWP-120 foundation bolts", None, "210 Nm", "cwp-120-manual", 2),
    ("Strainer mesh for the Blue Anchor pump", None, "mesh of 5 mm", "bap-115-manual", 2),
    ("How often is the seal changed on the CWP-120?", None, "8,000 hours", "cwp-120-manual", 2),
    ("How often is the seal changed?", "SUP-002", "5,000 hours", "bap-115-manual", 2),
    ("When do the bearings need grease?", "SUP-001", "2,000 hours", "cwp-120-manual", 2),
    ("At what vibration must I stop the CWP-120?", None, "7.1 mm/s", "cwp-120-manual", 2),
    (
        "The pump delivers too little water, what now?",
        "SUP-001",
        "blocked strainer",
        "cwp-120-manual",
        2,
    ),
    ("When should the wear ring be replaced?", "SUP-002", "1.2 mm", "bap-115-manual", 2),
    ("FICT-BAP-KIT-1", None, "FICT-BAP-KIT-1", "bap-115-manual", 3),
    (
        "How quickly can a Harbour Crest engineer come on board?",
        None,
        "48 hours",
        "cwp-120-manual",
        3,
    ),
    ("What voids the warranty?", "SUP-001", "parts of another make", "cwp-120-manual", 3),
    ("Where are the service engineers of Blue Anchor?", None, "Hamburg", "bap-115-manual", 3),
    (
        "Which pumps does the marine type approval cover?",
        None,
        "CWP-080",
        "marine-type-approval",
        1,
    ),
    ("certificate FICT-MTA-7120", None, "FICT-MTA-7120", "marine-type-approval", 1),
    ("When does the type approval expire?", "SUP-001", "31 July 2031", "marine-type-approval", 1),
    ("Is a pressure test needed before delivery?", None, "1.5 times", "marine-type-approval", 1),
    ("How much damage from lubricants is insured?", None, "2,000,000", "lubricant-insurance", 1),
    (
        "Does the insurance pay for a delay?",
        "SUP-004",
        "lost charter income",
        "lubricant-insurance",
        1,
    ),
    ("What must happen before the first start?", "SUP-001", "vent it", "cwp-120-manual", 2),
    ("Protection against corrosion in sea water", "SUP-001", "zinc anodes", "cwp-120-manual", 2),
    # Nothing in the documents answers these.
    ("Which canteen menu is served on Fridays?", None, None, None, None),
    ("What is the capital of France?", None, None, None, None),
    ("How do I reset my email password?", None, None, None, None),
    ("Who won the football match yesterday?", None, None, None, None),
    ("What is the share price of the company?", None, None, None, None),
    ("Which films are on television tonight?", None, None, None, None),
]


def write(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    documents = build()
    for document in documents:
        (folder / document["file"]).write_bytes(render(document.pop("blocks")))
    questions = [
        dict(zip(("question", "supplier_id", "expected_words", "document", "page"), q, strict=True))
        for q in QUESTIONS
    ]
    for name, value in (("manifest", documents), ("questions", questions)):
        text = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
        (folder / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    write(Path(sys.argv[1]))
