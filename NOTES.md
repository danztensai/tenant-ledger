# Notes
1. Chose: tenant isolation, per-row imports, duplicates, reversals, audit, as-of balance, support view: where money and trust break first.
2. Money is integer cents; >2 decimals or amounts over 1bn are rejected, never rounded. Balances are per currency (no FX).
3. Exact duplicates: DB unique (firm, external_id), race-safe; same id with different data -> 409, surfaced not hidden.
4. Lookalikes (same client/type/amount/currency/date, new id) are saved but flagged and listed in /flags until either side is reversed. POST /clients/{ref}/reconcile compares our balance with the custodian's and counts open flags to explain a gap.
5. Corrections are reversals dated today (own line in summaries); history is never edited. Entry + audit row commit together. Overdrafts are recorded with a warning: the ledger records what custodians report. Added period close (POST /periods/close): once closed, a quarter's balances can never change; forward-only, no reopen. Closing also snapshots each client's balances, so reports only sum entries since the last close.
6. Support gets an allowlist view (balances, last activity, count, under review) by exact client_ref; every lookup, hit or miss, is audited.
7. Risks: SQLite BEGIN IMMEDIATE serializes requests (safe, limits throughput); on Postgres lookalike/overdraft checks and period close need a per-firm lock (FOR UPDATE); an unexpected DB error rolls back the whole import (re-send is safe); backdated entries can change periods that are still open; demo keys are seeded; audit shares the DB (prod: SSO users, write-once audit store).
8. Skipped: transfers, FX, suspicious-activity rules, rate limiting, CSV upload, export: each needs rules agreed with the firm.
9. 100x: SQLite -> Postgres; snapshots only refresh when a firm closes a period -> schedule monthly closes or rolling snapshots; large imports -> background jobs; noisy tenants -> per-firm rate limits at the gateway.
