# Bollard user guide

Keep your conversation open; bring in a tool when you need it. This guide covers
the **studio-work-portrait** desktop layout and the companion terminal interface.
Names below are the default labels; [role profiles](roles.md) can extend or rename Studio
and Work. On narrow windows some controls show only icons—hover for their labels.

## Find what you need

- [Your first stream](#your-first-stream)
- [Arrange the window](#arrange-the-window)
- [Conversation and Questions](#conversation-and-questions)
- [Docker](#docker)
- [Docs, Files and Git](#docs-files-and-git)
- [Tests and Review](#tests-and-review)
- [Actions and helpers](#actions-and-helpers)
- [Information rail](#information-rail)
- [Terminal and phone](#terminal-and-phone)
- [Recovery and common surprises](#recovery-and-common-surprises)

## Your first stream

A **stream** is a branch and checkout for a piece of work. A **conversation** is
an agent's chat inside that stream. A **view** is where the app displays it.
Removing a view, starting a fresh chat and deleting a worktree are different actions.

1. Click **Choose a stream**, or the repository/stream name above a conversation.
2. Choose **Existing conversation** to return to a live terminal without starting
   another agent. Choose **New conversation** to open or prepare a checkout.
3. For a new conversation, choose **Studio** (planning and documents) or **Work**
   (implementation, tests and Docker), then the machine and repository.
4. Choose the starting point below, select Codex, Claude or Cursor, and submit.
   Watch the opening progress; use Retry after a reported failure rather than
   repeatedly submitting the same request.

| Start from | Use it when… | What is preserved |
| --- | --- | --- |
| New stream | You want independent work from the default branch or another selected base. | The base branch; a separate stream checkout is prepared. |
| Existing worktree | The branch already has a checkout on this machine. | Its files, branch and stream identity. |
| Existing branch | A local or fetched remote branch exists without an open checkout. | Existing local commits; recovery does not overwrite them with a remote version. |

The picker lists local and previously fetched branches. Use **Fetch** to discover new
remote branches. When you create a stream from a remote branch such as `origin/main`,
Bollard fetches that branch again and starts at the fetched commit. If the server
is unavailable, retry or explicitly select a local branch to work offline.
Reopening a stream keeps its own commit and edits.

A checkout folder and stream name are normally filled together;
use customization only when you need a different folder. Existing checkouts keep
their identity. Install and sign in to the selected CLI **on the agent machine**.

Studio and Work can use the same stream and handoff, but have separate
conversations. Switching the role for a new conversation does not rewrite the
role of a live chat. Coordinate overlapping edits between agents.

## Arrange the window

The default has two stacked stream views. Each has its own toolbar, large
conversation, optional tool panel **above** it and optional information rail on
the right. Changing one view's tool does not change the other stream.

| Window control | What it does |
| --- | --- |
| Agents need you | Count live agents waiting for input across connected machines and windows. Finished replies stay in Conversation. Click to focus the existing window; choose an agent when several need attention. |
| Spaces & agents | Show/hide the sidebar for browsing spaces and agent activity. |
| Add stream → Below | Add a stream view in a vertical stack. |
| Add stream → Beside | Add a view alongside the others. |
| Split a stream → top/bottom or left/right | Choose which view to split, then choose the conversation for the new slot. |
| In a separate Herdr window | Pick a stream for a separate desktop window, useful on another display. |
| Add stream → Restore windows | Bring back the other saved stream windows without quitting. |
| Move stream | Move an existing view within this window, into another open window, or into a new window. Choose above, below, left or right of the destination stream. |
| Close down workstream | Save and shut down a stream, or select **Only close the view** to hide it. |
| Repository / stream name | Reopen the picker to change what this slot displays. |
| Information icon | Show/hide this stream's information rail. |

On macOS, opening Bollard Herdr restores the saved stream windows on their
previous displays. The red button hides a window and keeps its layout. Move
or remove the last stream to stop restoring that window. Restoration reuses
existing agents and starts when you open the app. It adds no login item.

Connect or disconnect a display while Bollard is open and the windows adapt
automatically. Each combination of displays, orientations and resolutions
remembers its own window sizes and positions. On a new setup, Bollard spreads
windows across the available screens and tiles them when needed. Drag or
resize a window to update that setup. Your stream groups stay together.

**Move stream** sits beside **Add stream** in the window bar. With one stream,
it skips the source selection. The conversation, selected tool, information rail
and split proportions travel together; agents and worktrees are not restarted or
changed. Save editor drafts first. For moves between windows, the original view
is removed only after the destination confirms its conversation binding. If that
fails, the original remains open. If the source window becomes empty, choose
whether to close that Herdr instance or keep an empty window.

The attention indicator appears before the window controls. Ordinary idle agents
are not counted, and the same terminal in multiple views is counted once. Helpers
route to their stream’s window. If no matching window is open, a message asks you
to select the conversation with the stream picker. No preview or new window is opened. Window activation
targets the exact app instance on macOS and verifies that it came to the front;
navigation does not consume model allowance.

The toolbar groups related tools: **Conversation / Questions**, **Docs / Files /
Git**, and **Tests / Review**. A group's title follows the selected tool. **Actions**
is a menu of operations, rather than a viewer. **Conversation** returns attention
to the chat and closes the optional tool view.

A steady green **Conversation** button means the agent is ready for your next
message. Amber with a pulsing dot means an agent or workflow needs your input.
Red indicates a reported failure.

## Conversation and Questions

| Control | Use |
| --- | --- |
| Conversation | Focus the existing agent terminal. Chat and approvals remain with that agent. |
| Questions | Show agents or workflows that need input. |
| Answer here | Show the originating agent’s interactive terminal inside Questions. Answer its exact prompt while the main conversation stays separate below. |
| Back to questions (list icon beside Questions) | Return to the request list without stopping or restarting the child agent. |

Child-agent attention alerts open Questions in the parent stream’s existing
window when available. No extra stream or window is created. The pane includes
blocked agents and unread child responses; the selected child stays visible
while it continues working. Replies and permission choices go directly to that
child’s terminal, never to the parent. This does not launch agents or spend model
allowance on interpreting questions.

Questions depend on reported agent/workflow state. An empty panel does not prove
that every CLI has no pending approval. Check the conversation if an agent appears
stuck. Never approve a command solely to clear a badge.

After an agent exits, its terminal stays available. The launcher menu is explicit:

| Input | Result |
| --- | --- |
| `n` / `new` | Start a new chat with the current role/handoff prompt, in the same checkout. |
| `r` / `resume` | Open the selected agent's saved-history picker. |
| `r <ID>` | Resume a specific saved conversation. |
| `codex`, `claude`, `cursor` | Select the provider only; then choose New or Resume. |
| `n cursor` (or another provider) | Select that provider and start a new chat. |
| `s` / `shell` | Open a shell in this checkout. Exit the shell to return to the menu. |
| Enter | Redisplay the menu without launching anything. |

For an intentional fresh start after real work, prefer the checkpoint action below
so the outgoing agent saves context first. Chat history is not shared between CLIs.

### Copy and paste in remote conversations

Codex launched or resumed through Bollard in Herdr receives `HERDR_ENV=1`,
which forwards its clipboard writes to the viewer instead of only copying on
the remote host. This addresses a [known upstream compatibility issue](https://github.com/herdrdev/herdr-core/issues/84).
Already-running agents keep their old environment until their next normal
exit/resume; installing this fix does not restart them. It does not change
Claude or Cursor clipboard behavior.

For Herdr's own selection, try holding **Shift while dragging** to select text with Herdr instead of the remote
agent. **⌘C** copies that selection to your Mac; **⌘V** pastes from your Mac.
On Linux/Windows, use **Ctrl+Shift+C / Ctrl+Shift+V**. A message from an agent
about the “host clipboard” may refer to the remote machine. Panel buttons such
as **Copy logs** use the desktop app’s clipboard directly.

## Docker

A new Work conversation opens even when the project has no Compose file. For a runnable service, the Work agent uses the project's own startup instructions to create a minimal Compose setup, validate it and start the isolated stack. Studio and ordinary chat resumes do not trigger setup.

Docker shows the selected stream's Compose logs. Opening it does not start a stack.
Container health and memory summaries live in the Information rail.

When Work starts a managed stack, Compose reads the primary checkout's local
`.env` first. Put only stream-specific overrides in that worktree's ignored
`.env`. An explicitly empty value there clears the shared value. If neither
file exists, Work falls back to `.env.example`. Use **Start Docker** again
after editing settings. Viewing logs or reconnecting to a running terminal
doesn't refresh settings.

Work keeps each stream's project name, ports and API address separate. It
doesn't copy the shared file into the worktree. The private generated Compose
model contains the settings referenced by the project, so keep it out of Git.
Edit the source `.env` files, as Work regenerates `compose.env` on each start.

| Control | Effect |
| --- | --- |
| Start Docker | Prepare/start this stream's stack. It can build images and create containers; watch startup progress. |
| Startup output / Back to containers | Inspect startup output or return to container logs. |
| Retry startup | Retry a failed stack start after fixing its cause. |
| View last logs / Back to overview | Read retained logs when the stack is not active. |
| Following / Latest | Follow new output or jump back to the newest logs after scrolling away. |
| Freeze / Resume refresh | Pause/resume the viewer's updates; it does not pause containers. |
| Copy logs | Copy the currently displayed log text. |
| Refresh icon | Refresh the stream's Docker information. |
| Show details / Try again | Inspect an actual connection/configuration failure and retry reading it. |
| Ask a helper | Send the displayed log context to a separate read-only helper. |

The whale empty state means there is no active prepared stack to display. An actual
Docker access error has details; it is not treated as an empty healthy stack.

## Docs, Files and Git

Use the grouped picker to change the kind of content without replacing the chat.

| View | Contents |
| --- | --- |
| Docs | Markdown and `.txt` files. Markdown is rendered for reading. |
| Files | Repository files and their full current contents. |
| Git | Changed files and diffs, with the file hierarchy beside the change preview. |

Docs and Files prefer modified files when there are any; otherwise they show all
eligible files. **All files** lets you widen the list. Search filters paths.
The **Folders**, **File types** and **List** icons change grouping; expand directory
rows or use **Collapse folders** to reduce scrolling. Git provides the same grouping
choices for its changed-file list.

### Reading and editing

| Control | Effect |
| --- | --- |
| File row | Open that file in the tool panel. |
| File list / Hide list | Show/hide navigation to give the content more room. |
| Source / Preview | Switch Markdown between raw text and rendering. |
| Edit / Restore edit | Enter the editor or return to an existing draft. |
| Save | Write the edit to the selected checkout. It does not commit or push. |
| Keep draft / preview | Leave editing for preview while retaining the draft; this is not a saved file. |
| Refresh icon | Reload the file list and current file. |
| Ask a helper | Use the displayed document as context for a separate helper. |

You can also ask the lead, “Show me docs/…”. Its prompt tells it to route the file
to this viewer using `repo-read --show`, keeping the agent conversation separate.
If the target stream is not selected, the request may remain queued until you
select it. A queued request is not yet an opened file.

### Git operations

| Control | Effect |
| --- | --- |
| Stage / Unstage | Change the selected file's staging state. Unstage keeps its working edits. |
| Commit message + Commit staged | Commit already-staged changes; it does not automatically stage everything or push. |
| Update from main | Open a preview of merging the repository's default branch into this stream. |
| Merge branch… | Choose another branch/worktree's committed tip as the source. |
| Preview | Inspect incoming commits, changes and blockers before applying. |
| Fetch & preview | Update remote references, then inspect the proposed merge. |
| Merge into … | Apply the previewed merge when allowed. |

A source worktree contributes **committed changes only**. This is a merge into the
current stream—not a branch switch, rebase, automatic stash or push. Active work,
dirty/conflicting state or a stale preview can block it. Resolve the cause and
preview again; do not force a merge just to clear the panel.

## Tests and Review

These share one picker but do different jobs. **Tests** runs configured project
commands. **Review** asks an independent agent to assess evidence and implementation.
Opening either panel alone does not start a model review.

### Tests

| Control | Effect |
| --- | --- |
| Provider choice before first setup | Choose the child agent that inspects the project's existing test tooling. |
| First tests run | Start that separate setup helper, validate/save finite checks, then run them. The lead chat stays available. |
| Open test helper | Inspect the setup child if it needs attention. |
| Rerun tests | Run the saved project commands; no model is needed for a normal rerun. |
| Show / Hide commands | Inspect exactly what is configured to run. |
| Logs / Hide logs on a result row | Read output for that check. |
| Copy output | Copy the opened check's output. |
| Find why and fix | Replaces Rerun tests when failures are captured. Use the idle lead immediately, or automatically start read-only diagnosis and queue repair until the busy lead is idle. |
| Refresh icon | Read current run state without starting another run. |

Result rows represent configured checks/commands. Detailed test counts depend on
available project reports; unknown counts stay unknown. Timeouts, interrupted runs,
skipped coverage and incomplete results are not silently counted as passed.

Checks live in the stream's `tests-input.json`, with a review-input fallback.
See [focused validation and completion](workflow.md#check-completion-without-rerunning-tests)
for low/medium/high-risk expectations. A small visual edit should have focused
component/browser evidence, not an automatic full regression run.

### Validation levels

Run `work tests map <stream>` to see the rules matched by the Git diff.
Run `work tests plan <stream>` in the repository to see what would run,
which logs are reusable, what is deferred and which evidence is missing.
It starts no tests, agents or reviews. `studio tests` uses the same commands.
Use `work tests run <stream>` to queue the local checks on the agent host.

| Level | Automatic selection | During editing |
| --- | --- | --- |
| Quick · assets | Markdown, CSS, plain HTML, common images and fonts | Local UTF-8, conflict, binary header and Git diff checks, plus any selected project checks |
| Quick · front end | JS, TS, Svelte components and PHP views | Component and affected browser checks |
| Feature | SvelteKit server routes, PHP services, shared state, data additions and unknown code | Selected repeatable regressions and independent review before merge |
| Release | CI, Docker, dependencies, configuration, sensitive paths, data changes/deletions, storage deletions and migrations | Full standalone checks, independent review and technical owner handoff for high risk |

The highest rule wins across committed, staged, unstaged and untracked
changes. Renames count as a deletion and an addition. The comparison starts
at the merge base with the stream's review base, falling back to the local
remote default or main/master. The command never fetches. A missing base,
broad assessment, fresh request or merge checkpoint keeps full coverage.
Uncommitted edits on a newly forked stream do not count as a post-merge
checkpoint just because the base was a merge commit.
An explicit higher risk raises the level. An inline script raises plain HTML
to Feature. Storage content additions and updates are low risk. Only a new
empty PHP migration or literal disabled flag qualifies for its low-risk
exception. SQL and active migrations stay high.

For a new asset-only stream, run `work tests run <stream>` and then
`work complete <stream>` after it passes. The built-in check needs no model,
saved test suite, browser or GitHub runner. It checks text and file headers
in both staged and working copies, plus Git diff hygiene. Inspect the
rendering separately if the appearance matters.
Existing plans, findings, mandatory repository checks and release requirements
still apply. Local completion never pushes, merges or authorizes deployment.

For example, use `work tests plan my-grid --level quick` and then
`work tests run my-grid --level quick` for a spacing edit on a broader feature.
Use `--level feature` when grid navigation changes. Keep the existing broad
release plan in place. A medium-risk diff raises a Quick request to Feature.
High-risk diffs reject editing subsets. Use `--priority release` or `--priority post-merge` for the
full suite at those checkpoints. Add `--fresh` to bypass reuse.

For a large suite, the lead can include a `development` section in the
stream's `validation-plan.json`. Use existing selected check IDs from
`tests-input.json` or `review-input.json` and include any necessary setup
in execution order. For example, a grid and profile feature could use

```json
{
  "development": {
    "quick": ["grid-unit", "grid-ui"],
    "feature": ["grid-unit", "grid-ui", "rotation", "profiles"],
    "inputs": {
      "grid-unit": ["src/grid"],
      "grid-ui": ["src/grid", "src/toolbar"],
      "rotation": ["src/grid", "src/toolbar"],
      "profiles": ["src/profile"]
    }
  }
}
```

Use literal repository-relative file or directory names. Map shared code to
every consumer or leave it unmapped. A toolbar edit in this example can
reuse the profile and grid unit results. Unassigned files and saved environment
changes invalidate all mapped checks. Unmapped checks use the whole checkout.
Keep deployment checks out of editing lists and set `"reuse": false` for
checks that depend on live services. Keep mandatory repository checks in scope.

Editing subsets never replace the last full suite. The production gate
continues to require whole-checkout matches, intact logs, fresh external
checks, production freshness limits and independent verification.
Preview that separate gate with
`work review <stream> --preflight --target production --json`.

### Review and completion

| Control | Effect |
| --- | --- |
| Reviewer choice | Choose Claude (default), Codex or Cursor. It must differ from the implementation provider. |
| Prepare inputs | Create the acceptance/evidence inputs to fill before review. |
| Open inputs | Inspect existing review inputs. |
| Start review | Run the initial independent review when prerequisites are satisfied. |
| Review fixes | Request another focused review after addressing findings. |
| Check completion | Check the risk assessment and current evidence; do not rerun tests or call a reviewer. |
| Refresh icon | Read the latest review/completion status. |
| Ask a helper | Discuss the report separately; this does not turn an unverified review into approval. |

The panel shows risk, passed evidence and missing/stale requirements. **Completed**,
**Completed with limitations** and **Blocked** have different meanings; read the
limitations rather than treating every receipt as independent approval. A changed
source version can invalidate a previous review.

If the reviewer is unavailable, use **Install guide**, **Sign in**, **Open sign-in**,
**Copy command** and **Check again** as offered. Authentication happens on the agent
host. Review is not allowed to silently switch providers or hide missing evidence.

There is no fixed review-call cap. Subscription limits govern usage; automatic
Implement → Review runs remain bounded to four rounds and stop on quota errors
or incomplete evidence. Consult the [current review limits](agents.md#review-limits-and-usage)
for model settings and timeout details. A successful check or review never grants
permission to merge or publish automatically.

## Actions and helpers

| Action | What happens |
| --- | --- |
| Hand off to… | Pick a custom or built-in role, save and verify the checkpoint, then start that role on the same stream. [Configuration and safeguards](roles.md). |
| New conversation · same stream | Ask the current agent to save context, commit and push the checkpoint, then restart the conversation. This **does write commits and push**. |
| Open Studio conversation | Open/reuse the planning role for this stream. |
| Open Work conversation | Open/reuse the implementation role, including its Work setup. |
| Prepare implementation | Build/update the handoff, then ask Work to write an implementation plan and report readiness before coding. |
| Implement → Review | Start the guided implementation/validation/review flow with the selected implementer and independent reviewer. |
| Add scoped helper | Give a separate agent a bounded task; choose read-only research or isolated coding. |
| Pause workflow | Request a pause of the managed workflow. A current bounded operation may finish first; this is not a container stop or branch deletion. |

During **Hand off to…**, the stream header shows the current step and total
elapsed time. Each segment represents one checkpoint step. The active segment
pulses while work continues, including while Docker starts. Click the bar for
the latest update and choose **Checkpoint details** for the full checklist.
The conversation switches automatically when the destination is ready.

On failure, read the message, fix the cause and use **Retry unfinished step**
or **Retry** when available. Bollard checks the saved state before retrying.

### Parallel work in Studio and Work

For a real task, the lead delegates pieces that can make progress independently and works on the part that unblocks the rest. Studio might ask one helper to check audience evidence and another to find gaps in acceptance criteria while it drafts the brief. Work might assign an isolated component and ask a second helper to check a different integration point. Small edits, dependent decisions, ordinary resumes and startup checks stay with the lead. Say **“keep this task solo”** to opt out for a task.

In Herdr, the lead uses the stream’s scoped helper launcher. Research children are read-only. Coding children need a clean checkpoint and each gets a separate worktree. Give each a distinct assignment. New children stay under their lead and do not start children of their own. Automatic helpers use Codex, or Cursor for a Cursor lead, with the host’s CLI account. A provider limit leaves the remaining work with the lead. The lead collects the evidence, integrates changes and checks the result before independent review. Helpers use subscription quota.

New chats receive these instructions at startup. An explicit guided implementation or fix also carries them into an existing conversation. Ordinary resumes restore the saved chat without sending a prompt. In Zellij, the lead can use native child agents when its provider supports them.

### Ask a helper about this

Pane helper buttons carry a snapshot of the selected document, diff, log or report.
Review the context and question before submitting. The helper opens separately;
the lead conversation stays in place.

| Preset | Scope |
| --- | --- |
| Investigate failure | Explain evidence, separate hypotheses and propose the smallest next check/fix. No edits or test execution. |
| Pre-publication check | Check claims, links, tracking, consistency and missing assets. No publishing or edits. |
| Campaign follow-up | Read connected analytics for the requested dates/comparison and suggest a measurable experiment. No scheduling, posting, spending or recurring monitor. |

Codex and Cursor are the default helper choices; Claude can be selected explicitly.
Missing analytics access must be reported, not invented. These read-only helpers
are different from **isolated coding helpers** in Actions: coding helpers get their
own worktree, and their changes still need integration by the lead.

## Information rail

Open **Information**, then use its icon row to switch cards. The close icon hides
only the rail; Refresh reads current data.

| Card | What it tells you |
| --- | --- |
| Agents & progress | Stream agents, activity, model and reasoning details, and the stream’s auto-confirm switch. Unreported details remain unknown. |
| Conversation context | Available context-use information for the conversation. Not every provider reports the same data. |
| Usage & limits | Reported allowance windows, usage meters, reset information and account setup links. |
| Docker containers | Container state/health, uptime and memory usage/limit when reported. |
| Git status | A compact view of this stream's repository state. Use Git above for diffs and operations. |

Usage readings are snapshots, not billing guarantees. Codex may report short and
weekly windows; Claude usage can be read without sending a chat. The local review
call history is separate from either subscription's quota. Cursor's exact quota
is not exposed here—**Usage ↗** opens its dashboard. A Gemini setup/limits card does
not mean Gemini is supported by the workflow launcher. Available providers and
setup instructions are listed in the [agent guide](agents.md).

## Terminal and phone

### Heeler and native mobile clients

For the two-stream dashboard in Heeler, select **Herdr TUI** for the host and
set **herdr Session** to `studio-work-v2`. A blank session selects Herdr’s
default server. If the named session is stopped after a reboot, open
`repo-tui` on that host to bring back the dashboard and its saved stream pins.

Connect Heeler to the machine's **herdr-core** server to access the same
conversations. Bollard gives the selected CLI its own foreground terminal job,
so clients can identify the agent while our launcher keeps the role prompt,
stream lock and resume menu. Exiting or updating the agent returns terminal
control to that menu; the menu itself is not a running agent. Existing sessions
need their next normal agent exit/resume to pick up this change—installation
never interrupts them. Reattaching a viewer alone does not update the running agent.

For Heeler push notifications, install its **Host Helper** from the host's
herdr-core settings and enable the host under **Settings → Notifications**.
The launcher keeps the agent's native status reports; it does not fabricate
working, blocked or done notifications. Finite reviews, test runs, test-setup helpers, checkpoints and workflow jobs
exit when finished instead of leaving recovery shells. Their saved results and
finished terminal history remain available (`hc ls --all`). Interactive Studio,
Work and helper conversations keep their menus/shells; an agent reporting Done
is not considered dead and is never automatically closed. Older retained job
shells require a one-time inspection before closure.


Run `repo-tui` for Bollard's terminal interface. On installations with the optional
Herdr launcher wrapper, plain `herdr` opens it. Desktop and terminal attach to the
same remote terminals; they do not copy conversations onto the phone or laptop.

If a pinned terminal disappears, the dashboard reconnects when it finds one live
conversation on the same machine matching the repository, checkout, stream, role
profile and saved agent. If multiple conversations match, use **Change stream**
to select one. Reconnecting only attaches the viewer.

The terminal interface offers the stream picker, chat, Docs/Files/Git, Docker,
Tests/Review, information and workflow actions. It adapts to narrow displays;
follow its visible key hints rather than expecting desktop pixel-for-pixel parity.
Desktop-only window arrangement controls do not create phone windows.

| Interaction | TUI behavior |
| --- | --- |
| Herdr prefix + `o` | Change stream through the shared picker. |
| Prefix + `t` | Open tools. |
| Prefix + `i` | Open information. |
| Prefix + arrow keys | Move focus between panes. The prefix is your Herdr-configured prefix. |
| Docs/Files: `/`, `a`, Enter, Tab | Filter, toggle all/modified, open a file, move to preview. |
| Rendered Markdown: Links / Back | Follow a document link in the Docs pane and return to your previous place. |
| Panel footer hints | Refresh, helper, copy and back controls where available. |

Agent-requested file opening works here too: ask to see the file, and Docs opens
it separately from the conversation. On a phone, rendered Markdown and the link
picker avoid needing tiny mouse targets. Agent input keys still belong to the CLI
when its terminal has focus.

## Recovery and common surprises

| Symptom | Next step |
| --- | --- |
| No sessions found | Resume has no saved chat for that provider/workspace. Exit its picker and choose `n` if this is the first conversation. |
| Cursor keychain/login error | [Unlock and authenticate on the agent Mac](agents.md#cursor-recovery-on-a-remote-mac). Recreating a stream cannot fix authentication. |
| Stream exists but no worktree is listed | Its Git branch may have survived removal. Choose Existing branch to restore the checkout. |
| Stream says not open | The checkout exists, but a recognized lead conversation is not available; inspect/open its terminal. It is not proof the files are gone. |
| Review button unavailable | Inspect account readiness, inputs and subscription availability. Opening the panel does not start a review. |
| Test result is stale | Source or configured checks changed; obtain evidence for the current version. |
| Operation timed out | Inspect the existing operation/terminal before retrying; it may have succeeded. |

For transfer, safe removal and finishing merged work, see [Daily workflow](workflow.md).
For installation, SSH and platform limits, see [Setup](setup.md).

### Sharing open streams with iPhone and iPad

On iPhone and iPad, choose **••• → Sync from desktop**. The gear menu has the same action when all streams are folded. Sync replaces this dashboard’s open streams with the selection last published by Herdr desktop. It saves the result, including an empty selection. Changes on the Mac only reach your dashboard when you sync again. If a configured Herdr host is still connecting, your current dashboard stays unchanged.

On a wide display, the two accordion groups keep desktop windows together where possible. If all streams share a window, the groups follow its split. A folded phone shows the same streams in desktop order. You can change the split and open other conversations after syncing. Closing or replacing a view leaves the agent running.

Opening another workstream from the mobile picker adds a **Place** button to the desktop window bar if the workstream is not already open there. Click it in the window you want and choose a split, a new window, or **Keep on mobile only**. The mobile menu also lets you request placement for the current conversation.

### Closing a workstream

**Existing conversation** shows live conversations, including idle agents. A login shell left open after a reboot is hidden once Herdr reports that only the shell is running. Its worktree can still be opened from the worktree picker until you retire it.

In the window bar, click **− → Close down workstream**, pick the stream and review the preview before confirming. If there are pending changes, an idle lead agent updates the handoff, commits intentional changes, and pushes its own branch. If the agent needs approval, return to the conversation. With no running agent, shutdown can save an already clean checkout to its own feature branch. This also works for older worktrees that track the default branch. Closing one never pushes to the default branch. Uncommitted work then requires reopening the lead or saving the changes yourself.

**Save and clean up** selects cleanup by default. The preview lists idle managed Studio and Work conversations, finished child agents, empty recovery shells and eligible Docker volumes. Confirming closes the listed terminals and the lead, stops the stream’s Docker project and cleans ignored scratch files. If the worktree stays, Bollard keeps its test and review logs in place so you can reopen the stream with its evidence intact. Select **Keep scratch files and worktree** to keep other artifacts such as screenshots too.

Before closing an idle conversation, Bollard rechecks its identity and asks the agent to exit normally so its chat stays available in history. Working agents, pending approvals, other shells and running checks block shutdown. Use **Only close the view** to leave the stream running.

For a clean, verified merge, the default also removes the linked worktree (including ignored files such as `.env`), its local branch, its matching remote feature branch if present, and the listed private Docker volumes. If the remote branch has already been deleted, its verified local tracking entry is cleaned up too. A successful shutdown clears recovery entries for this checkout so the next reboot won’t reopen it. Select **Keep** for anything you need. Keeping scratch or a running Docker project also keeps its worktree. Individual volumes and branches can be kept independently where Git permits. An unverified merge preserves the checkout, branches and volumes. Saved agent chats, shared Docker resources, the primary checkout and backups outside this worktree remain available. The controller checks the commit and ownership again before deletion.

After shutdown, Bollard refreshes `main` from the stream’s remote when the primary
checkout tracks that remote’s `main`. It fast-forwards only a clean primary checkout
on `main`. The shutdown result reports a skipped refresh. Other worktrees keep their
own commits. Use **Git → Update from main → Fetch & preview** to inspect
incoming changes before merging them into an existing stream.
Previewing shutdown or choosing **Only close the view** leaves `main` alone.

After you confirm, you can dismiss the menu. Once shutdown succeeds, the window removes that stream’s pane. Closing the final stream also closes its Herdr window unless you selected **Keep this window open after cleanup**. A failed shutdown or an unsaved editor keeps the pane available. **Only close the view** still lets you hide a slot immediately and choose what to do with its last window.

To change from planning to coding on
an existing stream, use **Hand off to… → Work** rather than deleting it.
New conversations show prominent **Studio · Plan** and **Work · Implement**
choices; configured custom roles appear in the same switch, without a second
role dropdown.

### Published Docker ports and test freshness

The optional right-hand information panel’s **Docker containers** view shows
compact published-port badges aligned right with their copy controls inside each
container card. Container port/protocol and RAM-limit details are available on hover. The main Docker pane stays focused on logs. Use the copy icon to copy the host address, or the browser icon to open a web URL
on Herdr Desktop or the iPhone/iPad dashboard. The shared inspector uses the
published application protocol or the matching Compose `ports[].app_protocol`
(`http` or `https`), including on custom ports. When neither declares a protocol,
the Docker host tries a short TLS handshake on its own loopback interface for
running, wildcard-published web ports. This happens during the existing container
panel refresh. It sends no page request or credentials. Browser certificate checks
still apply. If detection is unavailable, the clients keep their common-port
suggestions. Remote addresses use the Docker
host, not the laptop. Remote loopback bindings need an SSH tunnel and do not
get a misleading clickable web URL. Database and UDP ports remain plain addresses.

**Stale** test rows describe historical commands, not current code. Their original
outcomes and logs remain available. Tests invoked directly in an agent conversation
are not automatically imported into the Tests pane. The standalone runner only
runs saved checks; it never fixes application code automatically. **Find why and
fix** is the explicit repair action (also a tappable button / **R** in the TUI).
It verifies stale failures first, handles broken runner commands as well as product
bugs, and preserves existing changes. When the lead is busy, one bounded read-only
Codex/Cursor helper investigates (up to five minutes); the controller waits up to
24 hours for that same lead to become idle, then sends the diagnosis and repair
request automatically. It never writes into the busy checkout or interrupts the
lead. If newer test evidence replaces the failures, the queued request is retired.
Progress appears in Tests on desktop and TUI. Repeated clicks reuse the request;
uncertain delivery is never retried automatically. Missing/closed agents and
helper failures are reported explicitly. This does not start a Claude review,
reset allowances, merge or push. A sent request is not a verified test pass. If delivery is uncertain, inspect the
conversation before retrying. **Implement → Review** remains the separate bounded
implementation and independent-review flow.

CLI equivalent: `work tests fix <stream> --target tID --json`. A normal model-free
rerun remains available with `work tests run <stream>`.

### Repair handoff recovery

A completed (`done`) lead can receive a repair just like an idle lead. Busy leads
keep their current task; the repair coordinator waits. A structured Herdr refusal
that explicitly says nothing was typed is safe to retry. Lost acknowledgements
remain blocked to prevent duplicate instructions. Retrying a legacy rejected
handoff reuses its saved diagnosis when the test run and lead still match; it
does not spend another model call. Old failing results are evidence to verify,
not proof that the current code still fails. No Claude review is started by this
recovery.

### Test repair progress

Tests shows a compact coloured stage and check totals in desktop and TUI:
**Investigating → Fixing → Rerunning tests**, followed by fresh passed/failed
results. **Waiting for lead** means the current task continues uninterrupted.
**Repair requested** confirms delivery only. Existing conversations that have
not reported a stage show **Agent working · stage not reported**; when finished,
**Awaiting verification** offers **Verify fix**. Old results are labelled
**Previous run**, never presented as proof of a successful repair.

New repair prompts report stages with `work tests progress <stream> --run <run-id>
--phase investigating|fixing|awaiting-tests|blocked --message 'short detail'`
(select one phase). These reports cannot grant passing status. Only the saved
runner results establish check outcomes; direct shell tests are not silently
imported. Logs remain available per check. Hover the stage for extra detail.
No extra reviewer calls or Claude allowance changes are involved.

### Auto-confirm safe commands

Open **Information → Agents & progress** in Herdr Desktop or **Information → Agent** on iPhone and iPad. **Auto-confirm safe commands** appears below the lead agent’s details. Turning it on or off in either app changes that worktree for both Work and Studio. Your choice survives retries, role changes and restarts.

On JumpBox, new Work and Studio streams start with auto-confirm on. The launcher applies this default once when it creates a new branch, including a transfer into a new destination stream. Existing worktrees keep their settings. Recovering an old branch into a fresh checkout starts with auto-confirm off.

The host opts in with a private file at `~/.config/bollard/auto-confirm-new` containing `1` followed by a newline (mode `0600`). Removing the file changes the default for future streams only. Hosts without this file start with auto-confirm off.

Managed Codex Work and Studio conversations pick up the native shell integration and stream tool on launch or resume. Both read the setting before each operation. Eligible ordinary shell commands run through the same bounded stream executor, including when the phone is disconnected. It supports local file listings and reads, process listings, grep, print-only sed ranges, health checks on a port published by the stream, and public Wikimedia Commons resources and Flickr photo pages saved to ignored scratch files (up to 16 MiB per download).

With auto-confirm enabled, eligible commands can be combined in pipelines, sequences, conditional chains and bounded file loops. Bollard checks every branch before running the first command. For example, one request can download two photo pages, extract license links with `rg`, and pass the results through `sort -u`, `head` and `cut`. Filename patterns and quoted loop variables can select files inside the worktree. The same filters work on `hc --skill` and on reports from helpers owned by the stream. An unsupported stage sends the whole request to Questions.

On JumpBox, the switch also covers local Git reads. For example, use `git ls` or `git ls-files` to list tracked files, `git log -n 10 --oneline` for history, and `git diff --cached --stat` for staged changes. It also handles `git status --short`, `git show HEAD`, `git ls-tree --name-only HEAD`, branch listings and revision lookups. A configured `git ls` alias with a different meaning, network operations and changes to the index, branches or worktree still go to Questions.

A Work or Studio stream can check a sibling’s current terminal screen when both worktrees belong to the same repository and have auto-confirm enabled. For example, `hc read t7 | tail -c 1500` returns the last 1,500 bytes of that screen. Reading a sibling’s scrollback or sending it input still requires approval.

On JumpBox, the switch covers Compose configuration queries such as `docker compose --profile deployment config --services`, including worktree-local Compose files and overrides. You can also inspect the existing stream project with `ps`, `logs`, `images`, `volumes`, `stats`, `top` and `port`, or start, stop, restart, pause, unpause and kill existing service containers. Build, push, exec and commands that create services from project files use the usual approval flow.

Plain `docker ps` lists the stream’s project. An explicit name filter such as `docker ps --filter name=nav-map-123 --format '{{.Names}} {{.Status}}'` also finds matching standalone test containers on the local Docker host. You can combine this read with a process listing such as `ps -Ao pid,etime,command | grep '[t]ests/' | cut -c1-215`.

Disposable Docker runs use a locally available image with isolated networking and no host mounts. Container removal, Compose teardown and container, network or dangling-image pruning target the selected Docker project. Use the usual approval flow for exec, volume removal, host-wide cleanup and other commands. Already-open approval requests stay in Questions. A session launched before the shell integration picks it up on its next normal resume.

After collecting a research report, the owning lead can retire its helper with `hc kill HELPER; hc rm HELPER` (or `&&`). Bollard verifies the managed launch record and completed turn, then asks the idle read-only Codex helper to exit and removes its finished terminal. An already exited research helper can also be removed on retry. Busy or blocked helpers, coding helpers, unrelated terminals and standalone kill commands use normal approval.

### Status, questions and phone Live Activity

Click the status beside the desktop stream name, or tap the TUI header badge
or press **u**. The badge fits on one line on a phone. Its detail shows the
current activity, the last confirmed step, and any action requested. Running
tests show the current check and saved check results. A completed run is
labelled as historical. A checkpoint can report that it is pushing before
Bollard has verified the remote commit. **Turn finished** means the reply is
ready to read. The window’s **needs you** count and pending Questions include
only live agents reporting that they are blocked. Errors fetching status
remain visible; this indicator is not a probe of Docker, the VPN or every
installed dependency. An ended conversation is different from a working agent.

In desktop and TUI **Questions**, each waiting agent shows its request and how
long it has been blocked, for example **Permission needed · Waiting 4m**.
Questions, sign-in requests and generic requests for input have distinct labels.
If the agent omits the request text, choose **Answer here** on desktop or press
**Enter** in the TUI to see the prompt in its original conversation. If the core
omits the timestamp, the row shows **Wait time unavailable**. The elapsed time
uses the existing status refresh and starts when the agent reports being blocked.

On the iPhone, in **Heeler → Settings → Notifications**, enable your JumpBox
host, tap it, then enable **Live Activity** (and **Done Notifications** if
wanted). The host's **herdr-core → Host Helper** page should say the helper is
running. The phone controls this permission; installing Bollard cannot enable
it remotely. Test it on the next normal agent task rather than interrupting a
working conversation. Live Activity shows ongoing agent status; notification
taps open the agent that needs you. Delivery depends on connectivity and iOS
notification/Focus settings. Existing Ubiquiti Teleport access is sufficient.

### Quieter Codex conversations

Bollard launches Codex with onboarding tips and informational server-version
notices disabled (`tui.show_tooltips=false`,
`tui.show_server_version_notice=false`). New conversations acknowledge their
role and readiness in one line, with blockers still reported. Role instructions
and handoff context remain intact; Codex may still display the initial prompt
and normal tool activity. Approvals, errors, progress and notifications remain
visible. These presentation defaults apply on the next normal agent start or
resume, including the resume picker; installing an update never interrupts a
running agent or rewrites existing chat history.

Settings: [Codex configuration reference](https://developers.openai.com/codex/config-reference/).

### Workflow skills in Heeler

Open a managed agent in Heeler, open **Skills** from its action menu (or type
`/` in Chat), select a skill and send it as a request:

| Skill | Result |
| --- | --- |
| `bollard-handoff` | Update durable context and build the current stream's implementation handoff; keep the current role. |
| `bollard-tests` | Inspect/run saved project checks, or use the existing first-run child when checks are missing. |
| `bollard-review` | Check readiness and launch the independent reviewer, preserving subscription settings and review guards. |

Add “status only” to Tests or Review to inspect existing results without starting
a run. Codex invokes skills with `$bollard-tests`; Claude and Cursor use their
skill slash menus. These are requests handled by the selected agent, not direct
iPhone buttons. They consume the selected agent's normal conversation usage;
a configured test rerun itself makes no model call, and review uses its selected
independent provider. They do not auto-approve commands or authorize unrelated
fixes, commits, pushes or role changes.

Use an idle agent, or wait for a safe task boundary. Do not stop a busy agent just
to use a skill. A review waits for stable source rather than interrupting another
agent that is editing it. The first-test helper follows existing Codex/Cursor
selection, without spending Claude review allowance on setup.

The installer copies the same three maintained skills into `~/.codex/skills`,
`~/.claude/skills` and `~/.cursor/skills` on the host running the agent. Reopen
Heeler's Skills picker to refresh discovery. If an already-running agent has
cached its skill list, wait for its next normal restart/resume; do not interrupt
it. Installing skills does not alter existing conversations. A custom agent
config home may need the skills installed there separately.

### Resuming without another startup task

Resuming a saved conversation restores its history without automatically sending
another role prompt or asking the agent to reread the whole handoff. Branch,
checkout and handoff identity checks still run in the launcher. New conversations
receive the complete current role instructions. Explicit handoff preparation and
implementation workflow requests still send their instructions; resuming alone
never starts those tasks. To adopt changed role instructions, use the checkpointed
new-conversation or Hand off to flow.

When an attention alert has no matching open desktop window, it offers the same
placement choices as Add stream: above/below or beside the current layout, split
an existing stream, or a separate window. The waiting conversation is preselected
in the shared picker. Opening it attaches to that conversation without starting
another agent. Existing windows are brought forward as before.
