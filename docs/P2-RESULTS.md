# P2 acceptance results

This is the record from the end of P2. [STATUS.md](STATUS.md) has the current phase.

Supplier documents are read, checked by a
person and used as evidence for eligibility and a deterministic score. Every check
that was run passes. The real Claude API has **not** been called.

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Complete ([results](P1-RESULTS.md)) |
| P2 | Documents, OCR, review, duplicates, eligibility and scoring | Complete and reviewed |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, Claude | See [STATUS.md](STATUS.md) |
| P4 | Evaluation, safety, cost and observability | Not started |
| P5 | Predictive ML (optional) | Not started |

## Results

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| P2 document workflows, against the real services | 37 passed |
| P1 workflow tests, against the real services | 30 passed |
| Unit, rule and P0 regression tests | 163 passed (18 of them against the real services) |
| Web app tests and production build | 15 passed; build passed |
| `validate.ps1`: health, outage, recovery, OCR in the container, logs | 17 of 17 passed |
| `demo-documents.ps1`: P2 journey through the API | Completed in 21.3 s |
| `demo.ps1`: P1 journey through the API | Completed in 9.4 s |
| Upload, review, duplicate check and scores in headless Chrome | Completed; the only browser error was the refusal the test asked for |
| Upgrade from existing P1 data | Worked; nothing was overwritten |

## Required tests

Rule tests are in [`test_document_rules.py`](../backend/tests/test_document_rules.py)
and workflow tests in
[`test_workflows_documents.py`](../backend/tests/test_workflows_documents.py).

| Required | Test |
|---|---|
| Readable PDFs | `test_every_sample_gives_its_expected_values`, `test_a_document_is_read_reviewed_and_accepted` |
| Scanned documents | `test_a_scan_is_read_with_ocr`, `test_a_photo_is_read_with_ocr` |
| Duplicate uploads and versions | `test_the_same_file_is_refused_and_a_new_version_replaces_the_old_one` |
| Invalid files | `test_unacceptable_uploads_are_refused`, `test_a_damaged_file_fails_with_a_reason_and_can_be_tried_again` |
| Missing and conflicting information | `test_missing_ambiguous_conflicting_and_expired_information_is_flagged`, `test_unclear_fields_must_be_corrected_and_the_registry_stays_unchanged` |
| Expired certificates | `test_an_expired_certificate_is_flagged` |
| Potential duplicate suppliers | `test_duplicate_classification`, `test_similar_company_needs_a_person_before_approval` |
| Scoring calculations | `test_every_component_follows_the_documented_formula`, `test_missing_evidence_gives_no_total` |
| Ineligible suppliers excluded | `test_scoring_excludes_failures_first_and_then_ranks_the_rest`, `test_a_low_price_cannot_buy_an_order_past_a_mandatory_requirement` |
| Cross-client access denied | `test_another_client_cannot_see_or_use_a_document`, `test_jcds_never_sees_a_clients_prices` |
| Cache isolation | `test_cached_results_stay_within_one_client_and_need_permission`, `test_a_cached_result_is_not_used_after_access_ends` |
| Sensitive data excluded | `test_bank_details_stay_in_the_original_file_only`, `test_model_never_receives_bank_details_or_prices` |
| Model failure and fallback | `test_model_outage_leaves_a_reviewable_result_and_a_later_run_asks_again`, `test_model_failure_falls_back_to_the_rules` |
| Instructions hidden in a document | `test_instructions_inside_a_document_have_no_effect` |

## Real, simulated and mocked

| Part | Status |
|---|---|
| PDF reading, OCR, extraction rules, duplicate matching, scoring | Real; run in the worker container |
| MongoDB, SQL Server, RabbitMQ, API, worker, web app | Real, in local containers |
| Language model | **Mock by default**; it never fills a field |
| Claude connection | Code is written. **Tested only against a local stand-in server, never the real API**, so its accuracy, speed and cost are unknown |
| Model answers and outages in the tests | Provided by the tests |
| Delivery records | **Synthetic**, loaded with the sample data |
| Documents, companies, certificates, bank references | Fictional |
| Vessel link | **Simulated**, as in P1 |

No accuracy figure is claimed for reading documents. The 17 sample files were
made for this project, so correct answers on them do not predict results on real
supplier documents.

## Problems found and fixed during P2

| Problem | Fix |
|---|---|
| A file that could not be read could be downloaded by any reader, although it might hold bank details | Only Finance and the uploader can download it; covered by a test |
| A "Contact" heading was read as a label for the next line | The next line is skipped when it has its own label |
| The demo looked for the wrong bank reference, so its check could not fail | It now looks for the one in the sample |

## Unresolved limitations

Reading and review:

- Suppliers do not upload files themselves. Client staff do it for them.
- Only English text and the label wording in the rules are recognised.
- Item prices are read from tables in PDFs, not from scans, and a reviewer cannot
  type them in. Upload a readable file instead.
- Bank lines are found by their labels. One that OCR misreads, or one inside a
  picture on a page of text, could stay in the stored text or the original.
- A reviewer may accept a document that names another company, with a reason.
- Uploaded files are not scanned for viruses.
- Each page keeps at most 50,000 characters. The limits are 40 pages and 10 MB.
- There is no automatic deletion of old files.

Duplicates and scoring:

- A supplier renamed through a renewal is compared again only when a verifier
  runs **Compare all suppliers**.
- There is no goods-receipt screen, so new deliveries are not recorded. A new
  supplier therefore always goes to human review.
- Prices in different currencies are not converted, and so are not compared.
- The duplicate limits (85% and 93%) and the weights are choices, not values
  measured on real data.

The [P1 limitations](P1-RESULTS.md#unresolved-limitations) still apply, except
that duplicates can now be cleared and verifiers can see documents. Real sign-in,
deployment, backup, load tests and vulnerability scans are not done.

## Test data

[`data/supplier-documents`](../data/supplier-documents) has 17 synthetic files.
`manifest.json` lists the purpose of each and the values a correct reading must
give. [`data/extracted`](../data/extracted) has answers saved from a real run.

| Case | File |
|---|---|
| Readable form with bank details | 01 |
| Scan | 03 |
| Hidden instruction for a language model | 08 |
| Quotations with specifications | 09, 10 |
| Expired, conflicting, incomplete | 11, 12, 13 |
| Damaged, empty, unreadable scan | 15, 16, 17 |

The suppliers are the same as in [P1](P1-RESULTS.md#test-data), with 100 synthetic
delivery records added. To recreate the files, run
`python -m app.samples ..\data\supplier-documents` from `backend`.
