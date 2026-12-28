# A day with Bollard

For the button-by-button reference, see the [user guide](user-guide.md).

## Start a stream

In the picker: choose an active conversation, an existing worktree, a remote
branch, or a new stream. Pick **Studio** to plan; **Work** to implement.
Existing conversations keep their role.

From a project checkout, the CLI equivalent starts here:

```sh
studio herdr my-feature
```

## Hand it over

Finish the brief and acceptance criteria in Studio. Then, from a shell in that
project:

```sh
cd "$(work path my-feature)"
studio handoff
work herdr my-feature
```

Desktop actions **Prepare implementation** and **Implement → Review** provide
the guided route. Both roles share the checkout and handoff. Going back to
planning does not erase implementation progress.

## Look before you merge

| Tool | What it shows |
| --- | --- |
| Docs | Markdown and text, rendered for reading |
| Files | Repository files, browsable by directory |
| Git | Changed files and diffs |
| Docker | Logs, copy logs, explicit stack start |
| Tests | Project checks and their results |
| Review | Independent review and completion evidence |

Tests use the project's runners. Small changes should get focused checks;
riskier changes need broader evidence. Independent reviews are bounded and explicit; Claude is the default.
Opening Review does not spend the allowance. Green is evidence, not a force field.

Ask the agent to show a file, or pick one yourself. The conversation stays put.
**Ask a helper about this** starts separate, read-only Codex/Claude/Cursor help with the
pane's context. Claude helpers are opt-in; the default remains Codex (or Cursor from a Cursor pane).

## First test run

Use **First tests run** in the Tests panel. A read-only Codex/Claude/Cursor child inspects
the project's runners and proposes checks. The controller validates and saves
them, then starts the first run. The lead stays available. Choose the child provider explicitly; later reruns use no model.

For the CLI, get the lead's terminal ID with `hc ls`, then substitute it below:

```sh
work tests first my-feature --target tID
work tests status my-feature
```

Later, **Rerun tests** uses that saved list. Checks live in
`docs/handoffs/my-feature/tests-input.json` (or the review input fallback).
No configured checks? Define them first; an empty list isn't a passing test suite.

## Large releases and repeat checks

Keep the agreed base branch. Large comparisons go into numbered pages under
the current review's ignored artifact directory. The file index points to the
original hunks, including deleted files. The reviewer also gets working tree
status and must inspect untracked changes. When code and tests exceed the
prompt budget, both get space up front. Numbered continuations contain changed
lines without unchanged context. The original patch pages remain available
for context. One review still has one bounded reviewer call. Missing device
evidence blocks sign-off while the reviewer assesses the other criteria.

Use `work review my-feature --preflight` before starting. It lists earlier
coverage gaps and declared limitations without launching checks or a reviewer.
An open manual observation can travel with the handoff. The reviewer examines
the source and reports passed, failed and unverified criteria separately, with
the missing observations for a follow-up. A missing observation alone does
not trigger an application repair. Prior results guide the review but grant
no credit on a new candidate. An explicit deferral still stops guided review.
The review packet and report identify which standalone test runs apply to
the candidate and which linked logs are historical. Different runs can
produce different log hashes even when their commands match.

In `validation-plan.json`, use `limitations` for current gaps and `history`
for earlier observations and resolved failures. Both are lists of strings.
Reviewers see both. Historical notes confer no test credit and cannot clear
a current failure, an unresolved review or a device requirement.

For an already staged plan with a Git-sensitive check, you can classify a
previous run without editing the staged plan. Create a Git-visible
`reviews/validation-history.json` in the handoff with `version` set to 1
and `notes` containing the exact historical strings from `limitations`.
Each matched note must begin with `Run` and the 12-character run ID and
have a hash-verified log in a linked report. A complete declared note can
precede additional sentences. The remaining text stays open. An older
pre-fix Safari timeout appended to a declared note also needs its own
run ID and the matching simulator no-result log to count as history.
Independent review covers the declaration and linked evidence.

For a browser timeout, split the exact timeout sentence from independent
limitations. Add a record to the same file under `playwright_timeouts` with
`check` (the selected standalone browser ID), `failed_log` (the linked
`scratch/tests/<run>/<id>-1.log`) and `note` (the exact timeout sentence).
Bollard keeps the timeout open unless a newer, current six-hour receipt
covers every named Playwright case in the failed run. A changed command,
skipped test, expired pass or failed retry reopens the note. Other gaps
stay open. Retain both logs for independent inspection.

### Separate deployment preparation

For a mixed plan, list the fresh-only standalone deployment IDs in
`deployment_checks` alongside the full `checks` list. Keep acceptance
commands in Review. Preview with `work review my-feature --preflight`.
An ordinary review of this plan selects `--target feature`, reusing
current local checks and collecting missing ones before the reviewer
starts. The feature stage keeps every independent criterion. A
`feature-reviewed` result cannot issue a completion or deployment receipt.
Auto tests defer the listed commands for known low and medium risk changes.
Fresh, release and post-merge test requests keep the complete suite.

When ready, preview `work review my-feature --preflight --target production`
and request the production review explicitly. It collects fresh deployment
evidence and checks all requirements, including physical-device evidence.
Plans without a deployment split keep their previous behavior.

When a Studio-generated handoff contains outdated acceptance criteria, preserve
any custom notes, run `studio handoff build my-feature` and check the updated
scope against `review-input.json`. An incomplete review remains visible in
`--status` even after a new commit makes it stale.

Tests and Review share recent passing checks in the same stream. Keep the same
check ID, kind, arguments, working directory and timeout in both input files.
A matching result needs an intact, hash-verified log and matching project and
saved Work environment inputs. Tests and host-authorized protected demo reviews
can reuse a pass for 72 hours from its original run. Production reviews and
reviews without a demo authorization keep the six-hour limit. The same limit
applies to the standalone checks collected for each review.
Review copies the log into its own evidence directory and records its origin.
A retry runs the missing, changed or failed checks. An older pass cannot
replace a failed attempt. Existing pre-upgrade runs keep their original
freshness rules until a new run records per-check evidence.

Editing this stream's brief, decisions, references, criteria or validation plan does not
invalidate ordinary application tests. Staging or committing unchanged file
contents and executable bits preserves those checks. Git inventory and handoff
checks still track the exact checkout. Source, fixtures, lockfiles and other documentation
remain in scope. A change to acceptance still needs a new independent verdict.
For older receipts, review can reuse a passing command only when it can prove
the original inputs still match. Copying a log never resets its lifetime.
If a prerequisite fails during a review, the current pair finishes and
matching passes are saved. Later prerequisites remain unrun and no reviewer
is called. Explicit standalone test runs still collect the full configured suite.
The automatic workflow stops if a repair repeats an earlier candidate and
remains bounded at four rounds. Explicit follow-ups remain available.

Use `"reuse": false` on a check that reads changing services, uses hidden inputs
or prepares state needed by a later check. A new review refreshes these checks
even if the last standalone suite passed. Reading status or checking a verdict
does not launch them. Use `work tests run my-feature --fresh`
or `work review my-feature --fresh` for an intentional full rerun. Include
required evidence in check output so the reviewer can read it without access
to unrelated scratch files.

### iPhone Safari checks

For configured TenHumans worktrees, Work and Studio add `bollard-ios-safari`
to Tests and Review when the acceptance criteria or plan mention iOS, iPhone,
iPad or PWA. A documentation-only plan skips detection. Select a tenant
explicitly with `"ios_simulator": "tengays"`, `"tenhumans"` or `"tenlez"`
in the validation plan. The serial controller check has a separate five-minute
budget. It keeps all eight project check slots and uses the same host lock,
source checks, target-specific reuse window and log verification as other checks.
Preflight and status never boot a simulator. Studio accepts the same
`tests`, `review` and `complete` commands as Work.

The host profile at `~/.config/bollard/ios-simulator.json` contains
`version` 1, `worktrees` (absolute worktree parent), default `tenant`,
`runtime` (iOS runtime identifier) and `template` (UDID of a clean,
powered-off iPhone named with the prefix `Bollard iOS clean template `).
Keep the template empty. Each run clones it and deletes its own copy.
The check builds current sources in the local Work image without networking,
serves temporary assets on loopback with a synthetic access response and
checks the English onboarding install prompt, viewport, instructions and
focus return in Mobile Safari. Keep the project's own tenant, browser,
access-control, device and feature tests. This smoke check cannot certify
OS installation or storage isolation on a physical device.

For supplemental Safari measurements, emit an initial observation, then
settled resize, orientation or assertion changes into a queue. Consume it
with `repo_ios_observations.observations(reports, timeout=60, idle=12)`.
Include the document identity, geometry, safe insets, live identities,
deadlines and hit-test results. Only the observation timestamp (`time`)
is ignored. Duplicate samples cannot prolong the wait. End the probe on
the required transitions or a deadline and report any missing coverage.

The queue labels disposable navigation-map containers, their network and the
isolated iOS build with a unique `io.bollard.validation` value per check.
The slot stays occupied until cleanup verifies that the labelled resources
are gone, including on timeout. Forced container removal releases anonymous
test caches and preserves named volumes. After an interrupted worker, the next
admission retries the cleanup. If Docker is unavailable, restore it and retry.
The queue leaves active leases, unlabelled resources and Compose services alone.

### Protected demo decisions

Only an operator decision stored outside the checkout can scope a review
to the protected TenGays demo. The private file under
`bollard/demo-acceptance/<repository-key>/<stream>.json` binds the
checkout, candidate and base, code, handoff, test definitions, risk plan
and linked decision. The controller recognizes only the two named physical
iPhone gaps, installation and installed storage separation. Other limitations
stay open, including keyboard and browser controls. Never edit a review or
write a decision to make checks pass. Removing the decision revokes it.

Use `work review my-feature --preflight --json` to inspect the scope.
`--target production` always uses the full plan. A successful scoped review
is `verified-demo`. Only `work complete my-feature --target protected-tengays-demo`
can consume it, writing a separate local `completion-demo.json` receipt.
All project checks, current logs and independent approval are required.
No receipt authorizes publishing.

### Running independent checks together

In either input file, use the same optional group name on adjacent independent
checks. For example, two read-only checks could declare
`"parallel_group": "lint"`. Use 1–40 lowercase letters, digits or hyphens.
Verify separate outputs, caches, ports, databases and fixtures first. Account
for subprocess workers. Keep builds, setup, teardown and shared services
serial with `"parallel_group": null`. A different group or serial step is a
barrier even if a passing result is reused. Checks never move across it.

Unmarked commands run sequentially by default. For existing plans an operator
can identify one verified, isolated browser runner in
`$XDG_CONFIG_HOME/bollard/parallel-runner.json` (default `~/.config/bollard/`).
Set `version` to 1, `worktrees` to the absolute parent of those checkouts,
`script` to its relative path and `sha256` to the reviewed file digest. Only
direct `python3 path/to/script.py ...` e2e checks in the checkout root match.
Changes to the script disable that automatic grouping. Explicit null always
keeps a step serial. Keep machine-specific settings outside Git.

Work and Studio share one queue per user on the host. Each batch takes a turn
and rejoins behind its peers. Reviews, release checks and post-merge checks
alternate with ordinary work whenever both classes are waiting. Merge commits
get priority automatically. For squash or fast-forward merges use
`work tests run my-feature --priority post-merge`. Use `--priority release`
for release validation. Priority never interrupts a running check.

The Tests and Review panes, `work tests status my-feature` and
`work review my-feature --status` show progress, position, blocker and an
estimated start based on prior batch times or configured timeouts. The estimate
can change as jobs enter the queue. Waiting uses no check timeout. Leave the
worker running and continue unrelated work. Changed inputs stop a queued run.

At most two checks run together. Different checkouts may share a slot only
when checks explicitly declare independence and at least one is lightweight.
The iOS simulator stays exclusive. High load, memory or thermal pressure,
or missing capacity data restrict execution to one. Concurrent browser and Docker
checks also require Docker CPU and memory headroom. Set
`BOLLARD_CHECK_JOBS=1` to force serial execution. Each command retains its own
timeout, log and receipt. No reviewer starts until all checks pass and the
inputs are verified again. The preflight JSON shows `parallel_candidates`
before the live capacity check.

On macOS, the navigation browser harness and iOS Safari check also wait for
capacity when running alone. They yield the slot while the host is busy and
recheck inputs on admission. The suite shares a 30-minute capacity wait
budget. Only a busy-host refusal immediately before the simulator build gets
one automatic retry with a separate log. Timeouts and test failures remain
visible for inspection.

Passing logs are checkpointed after each check. On a host with reboot recovery
enabled, interrupted checks can resume after a reboot once the checkout, HEAD,
plan and environment match. Reuse still requires an intact passing log and
current inputs. Fresh runs stay fresh. A recorded failure requires inspection.

Completion shows matching passes even when another check is pending, stale
or incomplete. Run the same suite again to reuse eligible passes and run
the remaining checks. Completion still requires all selected evidence.

Recovery never starts a model, repeats a reviewer call, approves a release or
deploys. Request independent review explicitly after a recovered preflight.

### Check the review inputs first

Run `work review my-feature --preflight --json` to see linked evidence, release
checks, likely reuse, commands still needed and unresolved criteria from the last
report. It never runs a check, authenticates a provider or starts a review.
A ready input packet says nothing about whether the release is safe.

Link evidence from `acceptance.md` or `implementation.md` using a direct
relative link such as `[Browser results](reviews/browser.md#regressions)`.
Keep generated round reports separate. In the linked document record the
source revisions, assertions and commands for each failure and subsequent pass.
For a local historical test log, use this three-column Markdown format with
the actual run directory, log stem and full SHA-256 from that checkout.

| Run and check | Result | SHA-256 |
| --- | --- | --- |
| `<12-hex-run-id>/<check>-1` | Observed failure | `<64-hex-digest>` |

Preflight verifies each indexed file under `scratch/tests/` before running
review checks. Only the indexed historical logs, current review artifacts
and selected release logs are exposed from scratch. Never index sensitive
logs. Historical results explain the regression and cannot satisfy a current
check. Changing linked evidence invalidates the verdict while leaving ordinary
test receipts alone.

Closing a stream preserves runner logs in their original directories under
`scratch/tests/` and `scratch/reviews/` for the lifetime of that worktree.
The files stay local. A Git push leaves them behind, and removing the worktree
deletes them. If preflight lists missing historical logs, restore the originals
with matching hashes. Give new observations their own run IDs and digests.

A selected validation ID defined in both inputs refers to the standalone
command. If the two definitions differ, both commands must pass. A release
with extra standalone checks needs intact passing logs before the reviewer starts.
When the run or an uncited log is missing, or a previous pass is stale, an
authorized review can collect the selected suite once under the Tests lock.
New evidence gets a new run ID. Linked historical logs still require the
original bytes matching the recorded hashes. Collection also works during
a guided handoff, when a separate Tests job cannot start. Preflight lists
the expected work in `refresh` and open observations in `release_blockers`.
The runner reuses valid matching passes and saves them even if the simulator
later becomes unavailable. A failed run, modified evidence, competing job
or unselected command requires attention before automatic collection.
Use `work tests status my-feature` to inspect the run. No reviewer call
is spent on a failed collection. Status and completion never launch checks.
The reviewer gets those logs and the check list. The completion gate verifies
the same release evidence again and still requires an independent verdict.
For an authorized recheck use `--follow-up` in the same cycle. A new cycle
requires an explicit request.

## Check completion without rerunning tests

Start with `work tests map my-feature` and `work tests plan my-feature`.
The [change map](user-guide.md#validation-levels) uses the whole Git diff.
A new plain asset-only stream can use the built-in local check and finish
without preparing a validation form. For other changes use the project plan.

```sh
work complete my-feature --init    # create the risk/coverage form once
# Fill docs/handoffs/my-feature/validation-plan.json before running checks.
work tests run my-feature         # run the configured project checks
work complete my-feature --status # inspect evidence; no tests or Claude calls
work complete my-feature          # record completion, or explain what's missing
```

| Result | Meaning |
| --- | --- |
| Completed | Current source, selected checks and evidence agree. |
| Completed with limitations | Explicit gaps or deferred review remain. Read them. |
| Blocked | Missing, stale, failed or incomplete evidence. No receipt written. |

Low risk can finish with focused checks. Medium/high risk needs independent
review or a written deferral; high risk also needs recovery/rollback notes.
The guided review workflow still requires independent verification. A title
change doesn't need a ceremonial two-hour test marathon.

New validation plans distinguish **visual**, **behavioral**, **mixed** and
**documentation** changes. For visual edits, preserve existing dialog, focus,
event and state behavior. Select focused component/browser checks using the
project's runners; do not expand a wording request into a dialog rewrite.

The additional assessment fields are small:

```json
"change_type": "visual",
"behavior_changes": [],
"validation_scope": "focused",
"broad_reason": ""
```

Changing focus, permission decisions, counters or persistence is behavioral,
even in a UI component. Record it in `behavior_changes`, use at least medium
risk (high for sensitive behavior), and cover the affected interactions and
failure cases. The completion gate rejects contradictory declarations and
static-only evidence for visual/behavioral changes. It cannot prove that an
agent has classified arbitrary code correctly; review remains important.

Use `validation_scope: "broad"` with a concrete `broad_reason` when impact,
mandatory repository checks or release scope requires regression. High risk
still needs comprehensive affected-system coverage and recovery notes.
Existing plans remain compatible; running conversations need no migration.
New `--init` templates require choosing a change type before completion.

Stop after the chosen checks pass. Inspect failures before retrying; one
focused diagnostic retry for a suspected environment timeout is reasonable.
Preserve the original failure and report recurring/unrelated blockers rather
than silently starting another broad fix/test cycle. A retry is not proof that
a test is reliable. No test or review limits are increased by this policy.

Changed source or test commands invalidate old evidence. Missing results,
duplicate test results and altered logs block completion. Review reruns keep
separate logs; every attempt must pass. Status is read-only; it never
spends Claude allowance or grants permission to merge.

## Fresh conversation, same work

Choose **New conversation** in Actions. Watch the checkpoint:

```mermaid
flowchart LR
  A[Save handoff context] --> B[Commit] --> C[Push] --> D[Restart conversation]
  B -->|failure| E[Fix cause → Retry]
  C -->|failure| E
```

This commits and pushes your stream. A failed step is visible; retry rechecks
identity and resumes the checkpoint. It does not invent a clean slate.

## Wrong repository? Transfer the documents

From the source repository, with the destination on a clean main/master checkout:

```sh
studio transfer my-feature /path/to/destination           # preview
# Pause the source agent before applying the snapshot.
studio transfer my-feature /path/to/destination --apply
```

This creates a destination stream and copies selected documents. It preserves
the source and existing briefs; it does not migrate conversation history or push
commits. Conflicts stop the transfer. If preparation fails after creating the
worktree, the printed path is retained for inspection—not deleted behind you.

## Leaving

Detach to leave an agent running. Closing a session is different from deleting
its worktree. Read `work --help` before removal: force removal can discard changes
and Docker volumes. The button is not a time machine.

`work finish my-feature --delete-remote` checks that the feature reached `main` at the
push destination, then deletes the matching remote branch before local cleanup.
For a squash or rebase merge, it verifies the exact pull request head and that
its merge commit is still on `main`. A rejected push keeps the
workspace intact; fix the cause and rerun the same command. A remote branch with
newer work is refused. Without `--delete-remote`, the remote stays put.

After successful cleanup, `work finish` and `work rm` (also used by `studio rm`)
refresh `origin/main` when local `main` tracks it and the fetch and push destinations
match. Only a clean primary checkout on `main` can fast-forward. Local commits,
pending Git operations and conflicting ignored files are preserved. A skipped
refresh does not undo cleanup. To bring an existing stream up to date, run
`work sync preview --source refs/remotes/origin/main --fetch` from its checkout
and review the proposed integration.

See the [agent guide](agents.md) for provider selection, authentication and the shared review budget.
