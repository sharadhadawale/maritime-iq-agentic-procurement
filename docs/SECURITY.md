# Security assessment

A self-assessment by the project's author with automated tests. It is **not** an independent
review or a penetration test. Results of the latest run are in the [status](STATUS.md).

## What is protected, and from whom

| Protected | From |
|---|---|
| A client's prices, budgets, contacts and documents | Staff of another client, suppliers, JCDS |
| Bank details | Everybody except that client's Finance; language models; vessels |
| Decisions: approvals, payments, orders | One person acting alone; any AI |
| A supplier's offers | Other suppliers |
| Passwords and keys | The repository, logs and traces |

Everything a user types, uploads or sends as a token is untrusted. So are the text inside
documents and every answer of a language model.

## Checks and their tests

The tests are in [`backend/tests`](../backend/tests). "Stack" means a check of the running
containers by `scripts\validate.ps1`.

| Risk | Protection | Tested by |
|---|---|---|
| Another client's data through the API | Client list in the signed token; one database and account per client | `test_another_clients_records_cannot_be_reached`, `test_mongo_credentials_cannot_cross_databases`, `test_sql_credentials_cannot_cross_databases` |
| Another client's data through MCP | Token for one user, client and server; checks in each tool | `test_mcp_refuses_invalid_and_foreign_requests`, `test_mcp_needs_a_token_made_for_it` |
| Another client's passages in search | One index per client; allowed documents are part of the query | `test_evidence_never_crosses_clients`, `test_database_accounts_cannot_open_the_other_index`, benchmark |
| Access that has ended | Live records decide in every search; stored results are checked and deleted | `test_a_withdrawn_document_is_gone_at_once_with_its_stored_answers`, `test_a_cached_result_is_not_used_after_access_ends`, `test_a_supplier_the_client_no_longer_has_leaves_the_index` |
| Instructions hidden in a document | No tool writes; code decides; claims are compared with their source | `test_instructions_inside_a_document_do_nothing`, `test_a_model_that_obeys_an_attacker_is_overruled`, `test_instructions_inside_a_document_have_no_effect` |
| Bank details reach a model, index, vessel or log | Lines removed while reading; separate role; events carry IDs only | `test_model_never_receives_bank_details_or_prices`, `test_index_holds_only_accepted_documents_and_never_bank_details`, `test_vessel_holds_no_bank_details_and_follows_the_assignment`, stack |
| A payment to an unchecked account | A second Finance user verifies it; the database refuses the link otherwise | `test_unverified_bank_details_never_become_a_payment_destination` |
| A supplier sees another supplier or the budget | Portal limited to the supplier in the token | `test_portal_shows_a_supplier_only_its_own_business`, `test_supplier_sees_only_its_own_portal_transactions` |
| Endless or costly model use | Two model and four tool calls per question; daily limit; limits per user | `test_the_budget_counts_and_stops`, `test_daily_cost_limit_stops_paid_calls`, `test_tool_calls_are_limited_per_user` |
| Model provider fails | Rules answer from the same facts | `test_provider_outage_falls_back_to_rules`, benchmark |
| SQL Server or RabbitMQ stops | Records wait in the outbox | Stack; `test_accounting_failure_is_retried_without_repeating_procurement` |
| A message arrives twice, late or damaged | Versions, three attempts, dead-letter queue | `test_duplicate_events_have_one_effect`, `test_late_events_do_not_bring_back_old_data`, `test_lasting_failure_goes_to_the_dead_queue_after_three_attempts` |
| A vessel is offline | Delivery waits and sends only the newest version | `test_offline_vessel_gets_the_newest_card_when_it_returns` |
| AI services are down | The ERP core does not use them | Stack: a whole order while PostgreSQL and MCP are stopped |
| Forged or old tokens | Signature, expiry, audience; demo sign-in does not exist in production mode | `test_bad_tokens_are_rejected`, `test_demo_sign_in_does_not_exist_in_production` |
| Harmful files | Type, size and page limits; read in a process of its own, without passwords | `test_unacceptable_uploads_are_refused`, `test_unreadable_files_give_a_clear_reason` |
| Secrets in the repository, logs or traces | `.env` is ignored; secrets are masked; only error types are recorded | `test_committed_files_contain_no_local_secrets`, `test_settings_never_reveal_secrets`, `test_the_trace_of_a_document_shows_every_step_and_no_content`, stack |
| Known faults in libraries | Versions fixed by hash; `scripts\audit.ps1` | Latest result in the [status](STATUS.md) |

## Known gaps

Ordered by importance for real use:

1. **No real sign-in.** Anyone who can open the demo may choose any user. Production mode
   removes that sign-in, but nothing replaces it yet.
2. **No encryption between services.** The ports are open to this computer only.
3. **No secret store and no rotation.** Passwords are in `.env`.
4. **The filter for hostile sentences knows only its own patterns.** It missed all nine new
   ones in the [evaluation](EVALUATION.md). It must not be counted as protection.
5. **A person can be misled.** A false statement in a real document is quoted correctly,
   and still false. The reviewer is the only check.
6. **Bank lines are found by their labels.** One that OCR misreads could stay in the text.
7. **Files are not scanned for viruses**, and system packages in the images are not checked.
8. **MongoDB audit records** are protected by the application only.
9. **Limits per user** for questions and tools exist. Other API calls have none.
10. Backup, restore and deletion of old data are not built.

With the real Claude API, questions, facts and passages leave the computer. The
[README](../README.md#optional-the-real-claude-api) lists what is sent.
