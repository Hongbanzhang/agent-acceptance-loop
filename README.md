# agent-acceptance-loop

**Freeze an acceptance contract, verify agent work only by evidence, and emit a
reviewable evidence pack.**

`acceptance-loop` is a small, dependency-free CLI that stops an agent run from
declaring itself finished. Instead of trusting the transcript, it turns "done"
into a machine-checkable contract, runs the checks, records what each check
actually saw, and produces an `EVIDENCE.md` that a human can review, reproduce
and roll back from.

```
init  ->  freeze  ->  checkpoint  ->  do the work  ->  check  ->  done  ->  evidence
```

`done` reads the recorded check run. If the checks did not pass, `done` refuses.
The agent does not decide completion; the evidence does.

## Why

AI coding agents write more code faster, but the layer that *checks* that code
did not keep up. The signals are consistent:

- 84% of developers use AI tools, but only 29% trust the output, and only 3%
  "highly trust" it — the trust gap is the real product surface
  ([Preuve, *Devtools Startup Ideas for 2026*](https://preuve.ai/blog/devtools-startup-ideas-2026),
  citing the Stack Overflow 2025 survey).
- A survey of 860 Microsoft developers found demand concentrated on the
  *verification* side of the workflow: quality signals embedded at authorship
  time, changes bounded to a reviewed scope, and explicit uncertainty. The
  authors call the pattern **bounded delegation** — absorb the assembly work,
  never the judgement of whether it is done
  ([arXiv:2604.07830, *To Copilot and Beyond: 22 AI Systems Developers Want Built*](https://arxiv.org/abs/2604.07830)).
- With 60,000+ agent skills and 18,000+ MCP servers, there is still no standard
  way to test whether a skill does what it claims; directories and stars are
  lagging indicators
  ([Skiln, *The State of AI Agent Tools in 2026*](https://skiln.co/blog/state-of-ai-agent-tools-2026)).
- Practitioners describe the same failure directly: "AI could write code and
  tests quickly, but I was still the person reviewing implementations, clicking
  through flows, checking logs... and deciding whether the result was actually
  correct" ([Agent Orchestrator, Hacker News](https://news.ycombinator.com/item?id=47562440)).

`acceptance-loop` is the smallest useful answer to that: a contract, a
verifier, and a pack. See [`docs/why.md`](docs/why.md) for the full rationale and
the design decisions.

## Install

```sh
git clone https://github.com/Hongbanzhang/agent-acceptance-loop.git
cd agent-acceptance-loop
pip install -e .
acceptance-loop --help
```

Python 3.9+. No third-party runtime dependencies.

You can also run it without installing:

```sh
PYTHONPATH=src python -m acceptance_loop --help
```

## Quick start

```sh
# 1. define what "done" means before touching anything
acceptance-loop init \
  --task "make add() return the sum of its arguments" \
  --criteria '[
    {"id": "C1", "title": "add(1, 1) returns 2", "kind": "command_output",
     "command": "python check_app.py", "expect": "^2$"},
    {"id": "C2", "title": "implementation adds", "kind": "file_content",
     "pattern": "app.py", "expect": "return a \\+ b"},
    {"id": "C3", "title": "change stays bounded", "kind": "scope_containment",
     "max_files": 5, "max_lines": 50}
  ]' \
  --unverified "visual appearance"

# 2. lock it in
acceptance-loop freeze --reason "criteria agreed with the requester"

# 3. (optional, before hard-to-undo work) take a rollback anchor
acceptance-loop checkpoint --note "pre-change snapshot"

# 4. do the work, recording usage as you go
acceptance-loop usage --model "my-model" --tokens-input 1200 --tokens-output 800 --cost 0.04

# 5. check — records evidence, exits non-zero if any blocking criterion fails
acceptance-loop check

# 6. the gate — refuses unless the latest check run passed
acceptance-loop done

# 7. the deliverable
acceptance-loop evidence
```

`evidence` writes:

- `EVIDENCE.md` — verdict, scope and containment, criteria results, evidence
  excerpts, checkpoint/rollback, cost, what was **not** verified, and the
  contract audit trail.
- `evidence.json` — the same content, machine-readable.

## Criteria kinds

| kind | checks | required fields |
|---|---|---|
| `command` | a command exits with the expected code (`expect: "exit 0"`, default) | `command` |
| `command_output` | a command's combined output matches a regular expression | `command`, `expect` |
| `file_exists` | a path or glob matches at least one file | `pattern` |
| `file_absent` | a path or glob matches no file | `pattern` |
| `file_content` | a file's content matches a regular expression (`match: any` or `all`) | `pattern`, `expect` |
| `scope_containment` | the change stays within `max_files` / `max_lines` | optional `max_files`, `max_lines` |

Every criterion may also carry `id`, `title`, `blocking` (default `true`) and
`weight`. Contracts are validated against
[`schemas/acceptance.schema.json`](schemas/acceptance.schema.json).

## Exit codes

| code | meaning |
|---|---|
| `0` | success, or the latest check run passed (`status` / `done`) |
| `1` | the latest check run failed, or the completion gate refused |
| `2` | contract missing/invalid, or the command could not be run |

The exit codes are part of the interface: an agent can branch on them without
parsing prose.

## What it guarantees

- **Verdict from evidence, not assertion.** `done` reads the recorded check run;
  a claim in the transcript is not evidence.
- **A bounded change.** `init` hashes the tree before work starts; the pack
  reports exactly which files were added, removed or modified and the
  approximate line churn, so scope creep is visible.
- **No silent contract changes.** `freeze` locks the contract; any change needs
  `amend --reason` and lands in the audit trail.
- **Honest gaps.** Whatever you could not check goes in `unverified` and is
  surfaced in the pack rather than hidden.
- **An error is not a pass.** A criterion that times out, or a file that cannot
  be read, is reported as `error` and counts against the verdict.
- **Shareable output.** Captured command output is credential-redacted before it
  is written.

## Skills

Two agent skills ship with the repo and follow the Agent Skills format
(`name`/`description` frontmatter):

- [`skills/acceptance-closure/SKILL.md`](skills/acceptance-closure/SKILL.md) — the
  full loop an agent should follow.
- [`skills/evidence-pack/SKILL.md`](skills/evidence-pack/SKILL.md) — how to
  present the pack and what it must contain.

Copy either directory into your agent's skills folder to use it.

## Try it

```sh
python examples/demo.py
```

The demo builds a throwaway workspace, runs the whole loop against a task that
fails first, and shows the gate refusing, then the pass and the generated
`EVIDENCE.md`.

## Tests

```sh
python -m unittest discover -s tests -t .
```

36 tests cover contract validation, every criterion kind, error and redaction
behaviour, evidence rendering, and a full CLI end-to-end run.

## Project layout

```
src/acceptance_loop/   CLI, contract, manifest, verifier, evidence
skills/                acceptance-closure and evidence-pack agent skills
schemas/               acceptance and evidence JSON schemas
tests/                 unittest suite, including CLI end-to-end
examples/              runnable demo and a sample contract
docs/why.md            rationale and design decisions
```

## License

MIT — see [`LICENSE`](LICENSE).
