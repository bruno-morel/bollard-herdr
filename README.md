# Bollard for Herdr

**Two streams. One place to keep your agents from wandering off.**

Plan in **Studio**, build in **Work**, inspect the results without losing the
conversation. Desktop, terminal and phone use the same Herdr sessions.

![Bollard showing Codex and Claude stacked beside a Cursor example stream](herdr/preview.png)

*Three example conversations in the public Bollard repository. Start with two
stacked streams, then split or add windows to suit your screen.*

```mermaid
flowchart LR
  S[Studio · plan] --> H[Git stream + handoff]
  H --> W[Work · implement]
  W --> T[Focused tests]
  T --> R[Review when warranted]
  R --> H
  D[Desktop] --- H
  P[Terminal / phone] --- H
```

## Run the checks locally

From the Bollard checkout on a Mac, run `python3 tests/local.py`. This runs
the source scan, isolated controller tests, clean installation walkthrough
and desktop tests on your working copy, including new files visible to Git.
Use Git, zsh, glow, ripgrep and Node 22 or newer. GitHub uses Python 3.11
and Node 22. The local run needs no push or GitHub runner and leaves GitHub
check status unchanged.

For application work in Work or Studio, [preview the checks for an edit](docs/user-guide.md#validation-levels).

## Install

[Install the prerequisites](docs/setup.md#prerequisites), then:

On macOS, the desktop app is `brew install --cask herdr-app`; the terminal app
is `brew install herdr glow`. They are separate installs. Bollard supplies the
workflow and layouts, not those applications; see the setup guide for `hc` and
remote-host prerequisites.

```sh
git clone https://github.com/bruno-morel/bollard-herdr.git
cd bollard-herdr
./install.sh all --check-deps # show every missing prerequisite, including hc
./install.sh all              # look first
./install.sh all --apply      # install desktop + terminal
```

| Want only… | Use |
| --- | --- |
| Desktop | `./install.sh desktop --apply` |
| Terminal / remote host | `./install.sh tui --apply` |
| An update | `python3 sync.py all` |

Keep Herdr desktop open during installation: first setup selects
**studio-work-portrait** automatically. Then use **Choose a stream**.
In a terminal, run `repo-tui`. No agent starts just because you installed a UI.
Installation checks required dependencies before changing files and prints
setup commands for anything missing. Sign in to agents and configure Docker
on the machine where you intend to run them; see the setup guide.

## What you can do

| Feature | Learn the controls |
| --- | --- |
| Open existing conversations, worktrees or branches; create streams | [Stream picker](docs/user-guide.md#your-first-stream) |
| Stack streams, split views and open separate windows | [Window layout](docs/user-guide.md#arrange-the-window) |
| Keep chat and pending questions together | [Conversation & Questions](docs/user-guide.md#conversation-and-questions) |
| Read/edit documents, browse files and inspect/merge Git changes | [Docs, Files & Git](docs/user-guide.md#docs-files-and-git) |
| Start a stream's Docker stack and inspect logs | [Docker](docs/user-guide.md#docker) |
| Run project tests, request independent review and check completion | [Tests & Review](docs/user-guide.md#tests-and-review) |
| Checkpoint a conversation or delegate scoped work | [Actions & helpers](docs/user-guide.md#actions-and-helpers) |
| Check agent activity, quotas, containers and Git status | [Information rail](docs/user-guide.md#information-rail) |
| Continue the same conversations from a terminal or phone | [TUI guide](docs/user-guide.md#terminal-and-phone) |
| Trigger handoff, tests and review from Heeler’s Skills menu | [Workflow skills](docs/user-guide.md#workflow-skills-in-heeler) |

**[Full user guide: every control, organized by panel →](docs/user-guide.md)**

## Pick your next five minutes

| Task | Guide |
| --- | --- |
| Connect laptop, server or phone | [Setup](docs/setup.md) |
| Install/sign in to Codex, Claude or Cursor | [Agent guide](docs/agents.md) |
| Use the file browser or Docker panel in another layout | [Standalone mods](docs/standalone-mods.md) |
| Create custom roles and hand off between them | [Role profiles](docs/roles.md) |
| Plan → code → test → review | [Daily workflow](docs/workflow.md) |
| Change Bollard itself | [Development](docs/development.md) |
| Rebuild the desktop layout | [Gallery recipe](herdr/RECIPE.md) |

Project documents live in `docs/`. Big temporary stuff goes in ignored
`scratch/`. Credentials, histories and machine settings stay out of this repo.
Your tokens have enough places to go already.

Tested on macOS Apple Silicon and Intel. Linux is unverified; Windows is not
supported. This is an independent project, not an official Herdr product.

[Apache-2.0](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

### Files and pictures in desktop conversations

In a Bollard desktop stream, **Command-click** a worktree path such as
`./docs/brief.md` to open it in that stream. Markdown, text, DOCX, ODT and
text-based PDFs open in Docs. Word, OpenDocument and PDF previews are
read-only text. Source files open in Files. Image links open the picture viewer. Web links use
your default browser. Relative links inside Markdown resolve from that document.

The conversation uses the agent’s original terminal and composer. Codex can
show a small local thumbnail within a reply. For a worktree image,
`repo-picture inline ./path/to/image.png` emits the Markdown and caches a
128-pixel preview in ignored scratch/. Command-click **Open original**
to open the picture, then choose **Actual size** for the original. The Bollard native desktop build also turns a sent image marker, or a verified image
link from the agent, into a clickable thumbnail in those same terminal cells.
A plain click opens the original at actual size. Matching happens against the
owning chat on its host, including after a scroll or resume. Ambiguous markers
stay as text. The stock Herdr app exposes sent uploads in the header gallery.
The gallery keeps three clickable thumbnails and the Conversation menu lists
up to six recent pictures from this chat, including verified Heeler uploads.
Raster decoding and PDF text previews currently require macOS on the
agent host.
