---
name: evidence-pack
description: Use when an acceptance loop run has passed its checks and a reviewable deliverable is needed, or when a user asks for proof, an audit record, a verification report, or evidence that agent-produced work actually works. Produces EVIDENCE.md and evidence.json from the recorded check run, the change manifest, the checkpoint and the usage log.
---

# Evidence pack

The evidence pack is the deliverable of an acceptance loop. It is written for a
human who was not in the room: it states what was claimed, what was actually
changed, how each claim was checked, what the checks saw, what was *not*
verified, and how to roll back.

Generate it with:

```sh
acceptance-loop evidence [--run <check run dir>] [--out <dir>]
```

Default output is `<contract dir>/evidence/`, containing `EVIDENCE.md` (human
review) and `evidence.json` (machine consumption).

## What must be in the pack

`EVIDENCE.md` is assembled by the tool and must not be edited by hand after
generation — regenerate it instead, so it always matches the recorded run. It
contains:

1. **Verdict** — PASS or FAIL, derived only from the recorded check run. If the
   run did not pass, the pack says so first and lists the blocking criteria.
2. **Scope and containment** — files added, removed, modified, total changed
   files, and approximate line churn against the baseline manifest captured at
   `init`. This is the answer to "what did this run actually touch".
3. **Criteria results** — every criterion with kind, status, duration and
   detail, including `error` criteria.
4. **Evidence excerpts** — the captured output tail for command criteria, with
   the path to the full output file.
5. **Checkpoint and rollback** — the snapshot directory and any git anchor.
6. **Cost and usage** — model, token counts and cost from the `usage` records.
7. **Not verified / residual risk** — the contract's `unverified` list.
8. **Audit trail** — freeze and amendment history, so a changed contract is
   never silent.

## How to present it

- Present `EVIDENCE.md` as the record of the work. Quote its verdict verbatim;
  do not paraphrase a FAIL as "completed with minor issues".
- If the verdict is FAIL, lead with the blocking criteria and what you intend to
  do about them. Do not ship the pack as if it were a passing one.
- Point reviewers at the specific sections rather than pasting the whole file:
  containment for "did it stay in scope", criteria results for "did it work",
  the unverified section for "what is still open".
- If `baseline_available` is false, say so: the pack cannot bound the change,
  which means `init` was run after the work started. Re-run the loop from
  `init` for a trustworthy pack.
- If the pack is being shared outside the team, note that captured output is
  credential-redacted automatically, and that it still contains file paths,
  command text and output — review it before posting publicly.

## When the pack is not enough

The pack proves what the criteria checked. It cannot prove what no criterion
covered. If the user needs a guarantee that is not in the contract, add a
criterion for it, amend the contract with a reason, re-run `check`, and
regenerate the pack. That is the whole point: the contract, not the summary,
defines what "done" means.
