# Notes
1. Chose: tenant isolation, per-row imports, duplicates, reversals, audit, as-of balance, support view: where money and trust break first.
2. Money is integer cents; >2 decimals or amounts over 1bn are rejected, never rounded. Balances are per currency (no FX).
3. Exact duplicates: DB unique (firm, external_id), race-safe; same id with different data -> 409, surfaced not hidden.
4. Lookalikes (same client/type/amount/currency/date, new id) are saved but flagged and listed in /flags until either side is reversed.
5. Corrections are reversals dated today (own line in summaries); history is never edited. Entry + audit row commit together. Overdrafts are recorded with a warning: the ledger records what custodians report.
6. Support gets an allowlist view (balances, last activity, count, under review) by exact client_ref; every lookup, hit or miss, is audited.
7. Risks: SQLite BEGIN IMMEDIATE serializes all requests (safe, limits throughput); on Postgres the lookalike/overdraft checks need a per-client lock; an unexpected DB error rolls back the whole import (re-send is safe); backdated entries can change past balances (next: period close).
8. Also risks: demo keys are seeded; audit shares the DB (prod: SSO users, write-once audit store).
9. Skipped: transfers, FX, suspicious-activity rules, rate limiting, CSV upload, export: each needs rules agreed with the firm.
10. 100x: SQLite -> Postgres; live SUM summaries -> monthly balance snapshots; large imports -> background jobs; noisy tenants -> per-firm rate limits at the gateway.
