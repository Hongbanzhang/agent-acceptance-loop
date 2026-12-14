# Why this exists

## The problem

Agents now produce artefacts faster than the process around them can check
them. The bottleneck moved from *writing* to *verifying*, and the verification
layer is where the value — and the gap — sits.

Three observations from the 2026 literature and practitioner writing:

1. **Trust is the constraint, not capability.** Most developers use AI tools
   daily, but a small minority trust the output. The downstream consequence is
   extra time spent correcting "almost right" code
   ([Preuve](https://preuve.ai/blog/devtools-startup-ideas-2026), citing the
   Stack Overflow 2025 survey).
2. **Developers want the quality signal moved left, and they want the boundary
   drawn explicitly.** A survey of 860 Microsoft developers produced 22 concrete
   systems developers asked for, overwhelmingly on the verification side —
   embedded quality gates, change-aware test generation, bounded refactoring
   with review gates, and provenance. The authors name the pattern
   **bounded delegation**: let AI absorb the assembly work, never the judgement
   of whether the work is done
   ([arXiv:2604.07830](https://arxiv.org/abs/2604.07830)).
3. **The agent tooling ecosystem has no standard way to test that a tool does
   what it claims.** With tens of thousands of skills and servers, discovery and
   quality signals are still review counts and stars
   ([Skiln](https://skiln.co/blog/state-of-ai-agent-tools-2026)).

Practitioners describe the failure in the first person. One builder, describing
why they built an orchestration layer: "the first bottleneck I hit was not code
generation, it was verification: AI could write code and tests quickly, but I
was still the person reviewing implementations, clicking through flows, checking
logs, inspecting database state, and deciding whether the result was actually
correct" ([Hacker News](https://news.ycombinator.com/item?id=47562440)).

The same report notes the other failure mode: agents that "declare victory too
early", leaving a confident summary where the work is not actually verified.
Several harness-engineering write-ups treat an independent verifier as a
structural requirement rather than an optional extra
([AWS Builder Center, *Closed-Loop Agent Control*](https://builder.aws.com/content/3Dg4IMNQvJ4Leyv2FKI3kB1USXe/closed-loop-agent-control)).

## The design

`acceptance-loop` is deliberately small. It is a contract, a verifier, and a
pack. Nothing else.

### 1. The contract is the definition of done

A run does not start from a prompt. It starts from a JSON contract that says
what "done" means in terms a machine can evaluate: a list of criteria, a scope
that bounds what may be touched, and an explicit list of things that will *not*
be verified.

The contract is frozen before work starts. After freezing, the only way to
change it is `amend --reason`, and every freeze and amendment is recorded in an
audit trail. This is the "bounded delegation" boundary made operational: the
agent can widen the scope, but not silently.

The contract hash covers only the semantically meaningful parts (`id`, `task`,
`scope`, `criteria`, `stop_on_fail`), so freezing or amending metadata does not
change what the contract says.

### 2. Verification is execution, not assertion

Each criterion is run. A `command` criterion is executed and its exit code is
compared to the expectation; a `command_output` criterion runs the command and
matches a regular expression against the captured output; file criteria check
the filesystem; `scope_containment` compares the current tree against the
baseline manifest captured at `init`.

Every criterion records its status, exit code, duration and a bounded output
tail. A criterion that cannot be evaluated — a timeout, a missing file, an
unreadable file — is reported as `error` and counts against the verdict. Errors
are never silently treated as passes.

### 3. Completion is gated on the recorded evidence

`done` does not ask the agent whether the work is finished. It reads the latest
check run and exits non-zero unless every blocking criterion passed. This is the
single most important behaviour in the tool: it makes "the agent says it is
done" and "the evidence says it is done" different things, and it gives the
second one the authority.

### 4. The evidence pack is the deliverable

The pack answers the questions a reviewer actually asks:

- **What was claimed?** — the frozen contract and its hash.
- **What was touched?** — added, removed and modified files against the baseline
  manifest, with approximate line churn.
- **How was it checked, and what did the check see?** — criteria results with
  captured output excerpts and paths to the full output.
- **What is not verified?** — the contract's `unverified` list, surfaced rather
  than hidden.
- **How do I roll back?** — the checkpoint snapshot and any git anchor.
- **What did it cost?** — usage records appended as the work proceeds.

Change detection is intentionally independent of git. The baseline manifest is
written at `init`, so the pack can bound the change even in a directory that is
not a repository. When git is available, `checkpoint` records the commit as an
extra anchor; when it is not, the filesystem snapshot is the anchor.

### 5. Output is safe to share

Captured command output is redacted for credential-like values before it is
written anywhere. The pack is meant to be attached to a review, a ticket or a
pull request, so it should not carry a secret that the command happened to
print.

## What this is not

It is not a test runner, and it does not replace one. It does not discover tests
or decide what to check — the contract does that, which is the point: the
criteria are written and frozen by a human or an agent before the work, so the
definition of done is explicit rather than inferred after the fact.

It is not an observability platform. It produces a per-run record, not a
streaming dashboard. If a team needs cross-run trends, this pack is the
machine-readable input to that, not a replacement for it.

It is not a security boundary. Criteria commands run with the user's own
privileges in the workspace. Freezing the contract constrains *scope and
evidence*, not the shell.

## Trade-offs worth knowing

- **Line churn is approximate.** The manifest stores hashes and line counts, not
  contents, so a heavily rewritten file can understate its churn. The pack labels
  the figure as approximate when additions or deletions are involved.
- **The pack is only as good as the criteria.** A contract with weak criteria
  produces a confident pack about weak checks. The tool makes the criteria
  visible and frozen, which makes them discussable — it does not choose them for
  you.
- **Change detection needs `init` to run first.** Without a baseline manifest the
  pack cannot bound the change, and it says so rather than guessing.
