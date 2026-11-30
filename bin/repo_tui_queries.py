"""Read-only refresh requests for terminal panels; no curses or workflow mutations."""

from functools import partial

from repo_stream_picker import label


def waiting_relatives(rows, lead):
    """Scope the compact terminal listing to this host and stream, including native children."""
    address = lead["address"]
    host, _, terminal = address.rpartition("/")
    checkout = label(lead, "checkout") or lead.get("cwd")
    stream = label(lead, "stream")
    live = {r["address"].rpartition("/")[2]: r for r in rows if r.get("state") == "live"
            and r.get("address") and r["address"].rpartition("/")[0] == host}
    members = {terminal}
    for key, row in live.items():
        tags = row.get("labels") or {}
        if stream and tags.get("repo-tools.stream") == stream and checkout and checkout in (
            tags.get("repo-tools.checkout"), tags.get("repo-tools.parent-checkout"), row.get("cwd")
        ):
            members.add(key)
    previous = set()
    while previous != members:
        previous = members.copy()
        members.update(key for key, r in live.items() if (r.get("parent") or "").rpartition("/")[2] in previous)
    return [r for key, r in live.items() if key in members and key != terminal
            and (r["status"].get("state") if isinstance(r.get("status"), dict) else r.get("status")) == "blocked"]


def queries(backend, row, tab, *, panel=False, attached=False, frozen=False):
    """Return lazy (cache key, callable, interval) requests for one stream."""
    row = dict(row)
    stream = label(row, "stream")
    terminal = row["address"].rsplit("/", 1)[-1]
    result = [
        ("lead", partial(backend.hc, "get", row["address"]), 1 if attached else 5)
    ]

    def call(key, script, args, period):
        result.append((key, partial(backend.call, row, script, args), period))

    def work(key, *args, period=5):
        result.append((key, partial(backend.work, row, *args), period))

    if panel and attached:
        def waiting():
            return waiting_relatives(backend.hc("ls").get("terminals", []), row)
        result.append(("waiting", waiting, 5))
    if panel:
        call("checkpoint", "repo-new-conversation.py", [stream, "--status", "--activity"], 3)
    if tab in ("docs", "files", "git"):
        result.append((tab, partial(backend.data, row, tab), 10))
    elif tab == "docker" and not frozen:

        def logs():
            value = backend.work(row, "observe", stream, "--json", "--status-only")
            if value.get("state") == "active":
                value.update(backend.call(row, "repo-logfeed.py", ["poll", stream]))
            return value

        result.append(("docker", logs, 2))
    elif tab == "tests":
        work(tab, "tests", "status", stream, "--json")
    elif tab == "review":
        work(tab, "review", stream, "--status", "--json")
        work("completion", "complete", stream, "--status", "--json", period=15)
    elif tab in ("agents", "questions"):
        result.append(("agents", partial(backend.data, row, "agents", terminal), 5))
    elif tab == "usage":
        call("usage", "repo-provider.py", ["status"], 30)
        work("review", "review", stream, "--status", "--json", period=30)
    elif tab == "services":
        work(tab, "observe", stream, "--json", "--status-only", "--metrics", period=15)
    elif tab == "git-info":
        result.append(("git", partial(backend.data, row, "git"), 10))
    if tab in ("agents", "questions", "context", "usage"):
        call("metadata", "repo-panel.py", ["metadata", terminal], 30)
    return result
