---
name: acceptance-closure
description: Use when starting any non-trivial task that an agent will execute and then report as complete — coding, refactoring, document work, migrations, file transformations, or multi-step automation. It freezes a machine-checkable acceptance contract before work starts, runs only evidence-backed verification, and refuses to declare completion until every blocking criterion has passed. Use it whenever "done" would otherwise be the agent's own claim.
---

# Acceptance closure

You do not decide that work is complete. The recorded evidence does. This skill
turns that principle into a repeatable loop so a run can be reviewed, reproduced,
and rolled back instead of argued about.

The tool is `acceptance-loop` (install with `pip install -e .`, or run
`python -m acceptance_loop` from the repo). Standard library only.

## The loop

Run these steps in order. Do not skip a step because the task looks simple.

1. **`init`** — create the contract and capture the pre-work baseline.

   ```sh
   acceptance-loop init --task "<one sentence: what this run must achieve>" \
     --criteria '<JSON array of criteria>' \
     --unverified "<things this run will not verify, comma-separated>"
   ```

   `init` writes `acceptance.json` and hashes the current tree into
   `.accept/manifest.baseline.json`. That baseline is what later makes "what did
   this run touch" a fact rather than a memory. **Always run `init` before
   making changes**; without it the evidence pack cannot bound the change.

2. **Fill in the criteria.** A criterion is only useful if a machine can evaluate
   it. Use one of these kinds:

   | kind | what it checks | required fields |
   |---|---|---|
   | `command` | a command exits with the expected code (`expect: "exit 0"`, default) | `command` |
   | `command_output` | a command's combined output matches a regular expression | `command`, `expect` (regex) |
   | `file_exists` | a path or glob matches at least one file | `pattern` |
   | `file_absent` | a path or glob matches no file | `pattern` |
   | `file_content` | a file's content matches a regular expression | `pattern`, `expect` (regex) |
   | `scope_containment` | the change stays within `max_files` / `max_lines` from the contract scope | optional `max_files`, `max_lines` |

   Each criterion may carry `id`, `title`, `blocking` (default `true`) and
   `weight`. Write criteria that fail on the *current* state if the work is not
   done — a criterion that already passes at `init` time proves nothing.

3. **`freeze`** — lock the contract as the definition of done.

   ```sh
   acceptance-loop freeze --reason "criteria reviewed with the requester"
   ```

   After this, editing the contract requires `amend --reason`, and every
   amendment lands in the audit trail. If the requirements genuinely changed,
   amend — do not quietly edit a frozen contract.

4. **`checkpoint`** (recommended before destructive or hard-to-undo work).

   ```sh
   acceptance-loop checkpoint --note "pre-change rollback point"
   ```

   This snapshots every in-scope file into `.accept/snapshots/<timestamp>/`.
   If the result is wrong, restore from that directory.

5. **Do the work.** Change only what the contract's scope allows. Record model
   usage as you go so the pack can report cost:

   ```sh
   acceptance-loop usage --model "<model>" --tokens-input 1200 --tokens-output 800 --cost 0.04
   ```

6. **`check`** — evaluate every criterion and record the evidence.

   ```sh
   acceptance-loop check
   ```

   This writes `evidence/runs/<timestamp>/` with `checks.json`, `checks.md`,
   `checks.jsonl` and per-criterion output files, and updates
   `.accept/latest_check.json`. It exits `0` only when every blocking criterion
   passed. If it exits `1`, the work is not done — see the failures, fix them,
   and check again. Do not re-run `check` in a loop hoping for a different
   verdict; fix the failing criterion.

7. **`done`** — the gate.

   ```sh
   acceptance-loop done
   ```

   Exits `0` only if the latest check run passed. If it exits `1`, report the
   blocking criteria honestly, stop, and do not present the work as complete.
   Say plainly what remains unverified rather than summarising the work as
   finished.

8. **`evidence`** — emit the reviewable pack.

   ```sh
   acceptance-loop evidence
   ```

   Writes `EVIDENCE.md` and `evidence.json`. See the `evidence-pack` skill for
   what the pack must contain and how to present it.

## Rules that make this work

- **Evidence, not assertion.** `done` reads the check run. A statement in the
  transcript that the work is finished is not evidence.
- **No silent scope creep.** If you find yourself changing files outside the
  contract's scope, add a criterion for it, amend the contract with a reason,
  and re-check.
- **Declare what is not verified.** Anything you could not check — visual
  appearance, a third-party service you had no credentials for, a timing
  behaviour — goes in the contract's `unverified` list. An evidence pack that
  hides its gaps is worse than no pack.
- **A criterion that errors is not a pass.** `check` reports `error` for
  timeouts, missing files, or unreadable content, and those count against the
  verdict. Fix the cause rather than deleting the criterion.
- **Redaction is applied automatically** to captured command output before it is
  written, so the pack is safe to share.

## When to relax this

For a one-line change with an obvious, immediately observable result, `init` →
`freeze` → `check` → `done` still applies, but a single `command` criterion is
enough. The point is to never let the *shape* of the work decide how much
verification it gets.
