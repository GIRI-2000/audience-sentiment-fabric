# Delivery approach: standard PDLC with intent-driven engineering

The work followed a standard product development life cycle: discovery, design, build, test, deploy, operate. Each phase started from a stated **intent** (the outcome and how we would know it was met) before any code. AI assisted every phase, and a human approved the decisions.

| Phase | Intent | What was produced | Exit check |
|---|---|---|---|
| Discovery | Understand what the business needs to decide and which data problems block it | Problem interpretation, data inventory, list of exception cases, assumptions (`01_problem_and_assumptions.md`) | Every must-have in the brief maps to a planned capability |
| Design | Choose an architecture that is trustworthy, re-runnable and cheap | Medallion design, gold star schema, AI schema and taxonomy, model choice and cost, security design (`02_architecture.md`) | Design reviewed by Giri; one requirement changed (generic PDLC) |
| Build | Implement config-first so new sources and rules are data, not code | Generator, `transforms.py`, 6 notebooks, `pl_master`, semantic model, report | Each notebook runs green in Fabric |
| Test | Prove each rule and each exception path | 35 unit tests; standard and exception scenario runs with evidence (`05_evidence.md`) | Tests pass; every scenario has measured evidence |
| Deploy | Repeatable, scripted deployment with no secrets in code | `deploy/01..06` scripts using the Fabric REST and OneLake APIs; Key Vault for the key | A clean workspace can be rebuilt from the repo |
| Operate | Make health visible and recovery routine | `ops_*` tables, Data quality & ops report page, alerts, runbook (`04_runbook.md`) | A failed run is visible, explained and recoverable by re-running the batch |

**Intent examples used to steer the build**

* "A viewer counted once": every subscriber ID variant maps to one canonical ID, or the row is quarantined. It is never guessed.
* "Nothing silently dropped": every row that leaves the happy path is counted in a quarantine table or the reconciliation log.
* "Every insight traceable": each AI result carries a verbatim quote, file and page, plus a confidence score.
* "Re-run is free and safe": same batch, same results; AI results cached.
