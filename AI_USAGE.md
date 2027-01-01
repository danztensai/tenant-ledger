# AI usage

## Tools
Claude Code (Claude Opus 5.5) as the lead, writing the app code, plus helper agents: two writing tests against a fixed interface contract, one for Docker/docs drafts, and one independent reviewer. I reviewed every change and can explain every line.

## Key prompts (paraphrased)
- Which of the 7 problems fit in one hour, and what should be skipped?
- "Treat it as a real system that other people's money depends on": review the design with that lens.
- Clause-by-clause coverage check of the 7 problems; fix the real gaps.
- How can support staff see only the minimum they need?
- Approach for tenant isolation and safety under concurrent use.
- Add a real end-to-end test (live server, real HTTP), and README with venv and Docker.
- After the core was done: "what else would solve their problems, without going out of scope?" → period close, reconciliation, balance snapshots; asked for everything to be re-verified after each addition.

## Corrected / rejected
- Initial scope too big: cut transfers, DB triggers.
- Duplicates only caught by external_id: added lookalike flagging (saved, flagged, listed).
- Audit actor was the system key: changed to per-person keys so every action names a person.
- Money-safety pass: same-transaction audit, no rounding, amount cap, fail-closed auth, overdraft warns instead of rejecting.
- Support originally used the general balance endpoint: replaced with a dedicated allowlist view built from aggregates.
- Considered a separate builder agent for app code: decided against it, to keep one author and a time buffer.

## During the build
- The reviewer agent found two bugs the passing suite missed: a user-chosen external_id `reversal-of-<n>` could make an entry impossible to reverse, and summaries showed negative outflows after a reversal. Fixed (reserved prefix; reversals as their own line) with regression tests.
- It also flagged tests too loose to fail (concurrency passed even if 9/10 threads crashed; summary test didn't pin buckets), unaudited support misses, and flags that never cleared when the original was reversed. All fixed.
- A demo run showed a backdated duplicate still inflating an old month's summary after its reversal; added period close so reported periods can be locked.
- Added reconciliation (ledger vs custodian balance, counting open duplicate flags) for problem 2's "nobody notices until the balance looks wrong".
- Added balance snapshots at period close for problem 6 (slow reports); a test proves closing changes no number, and a white-box test proves reads use the snapshot.
- A second review of period close/snapshots found no correctness issues; fixed its small items (month=0001-01 gave a 500, reversal guard against closed periods) and noted that Postgres would need a per-firm lock.
- Before each push: full suite, e2e against a live server and the Docker container, and a fresh clone following the README.
- Rejected catching every DB error per import row (can leave the transaction half-broken); documented the whole-import rollback in NOTES instead.
