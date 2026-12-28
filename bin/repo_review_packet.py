"""Keep reviewer argv small without changing the merge base or omitting hunks."""

import hashlib
import json
import re
from pathlib import Path

INLINE_BYTES = 90_000
PAGE_CHARS = 16_000
READ_CHARS = 220_000


# Restrict evidence to this handoff's named, visible reports, its optional
# history declaration and explicitly hash-addressed historical runner output.
LINK = re.compile(r'\]\(\s*<?((?:\./)?reviews/[^#)>\s]+\.md)(?:#[^)>]*)?>?\s*\)')
LOG_ROW = re.compile(
    r'^\s*\|\s*`(?:scratch/tests/)?([a-f0-9]{12}/[a-z0-9-]{1,48})(?:\.log)?`\s*\|[^|\n]*\|\s*`([^`\n]*)`\s*\|\s*$', re.M)


def linked_evidence(root, stream, git, safe):
    """Resolve direct links only. Never recursively follow a report's links."""
    directory = f"docs/handoffs/{stream}/"
    links = set()
    for name in ("acceptance.md", "implementation.md"):
        path = safe(root, directory + name)
        if path.is_file():
            links.update(directory + str(Path(ref)) for ref in LINK.findall(path.read_text()))
    history = directory + "reviews/validation-history.json"
    if not links and not safe(root, history).exists():
        return {}
    visible = set(git(root, "ls-files", "--cached", "--others", "--exclude-standard",
                      "-z", "--", directory + "reviews", raw=True).split(b"\0"))
    manifest = {}
    total = 0

    def record(rel, limit, expected=None):
        nonlocal total
        path = safe(root, rel)
        if not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise RuntimeError(f"Missing, empty or oversized review evidence: {rel}")
        total += path.stat().st_size
        if total > 8_000_000 or len(manifest) >= 96:
            raise RuntimeError("Focus linked evidence on the selected criteria (96 files, 8 MB total)")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if expected is not None and digest != expected:
            raise RuntimeError(f"Historical log does not match the recorded SHA-256: {rel}")
        manifest[rel] = digest
        return data

    if safe(root, history).exists():
        if history.encode() not in visible:
            raise RuntimeError("Validation history must be visible to Git")
        record(history, 32_000)
    missing = set()
    for rel in sorted(links):
        if re.search(r"/[0-9a-f]{12}/round-\d+\.md$", rel):
            continue  # Generated review history is separate from the proof being reviewed.
        if rel.encode() not in visible:
            raise RuntimeError(f"Linked review evidence is missing or ignored: {rel}")
        text = record(rel, 256_000).decode()
        if not text.strip():
            raise RuntimeError(f"Empty review evidence: {rel}")
        for key, digest in LOG_ROW.findall(text):
            log = f"scratch/tests/{key}.log"
            if not safe(root, log).exists():
                missing.add(log)
            else:
                record(log, 8_000_000, digest)
    if missing:
        names = ", ".join(sorted(missing)[:96])
        if len(missing) > 96:
            names += ", …"
        raise RuntimeError(f"{len(missing)} missing historical log{'s' if len(missing) != 1 else ''}. "
                           "Restore originals matching the recorded SHA-256 hashes. "
                           f"Record any new runs separately. Missing files: {names}")
    return manifest


def checked_bytes(path, expected):
    if not path.is_file() or path.stat().st_size > 8_000_000:
        raise RuntimeError("Review evidence unavailable or too large")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("Review evidence changed during inspection")
    return data


def pages(text, kind, artifacts, manifest):
    """Prefer whole lines, but keep even a minified single line bounded."""
    start = 0
    offsets = []
    while start < len(text):
        stop = min(len(text), start + PAGE_CHARS)
        if stop < len(text):
            newline = text.rfind("\n", start, stop)
            if newline >= start:
                stop = newline + 1
        name = f"{kind}-{len(offsets)+1:06d}.txt"
        data = text[start:stop].encode()
        with (artifacts / name).open("xb") as out:
            out.write(data)
        manifest[name] = hashlib.sha256(data).hexdigest()
        offsets.append(stop)
        start = stop
    return offsets


TEST_PATH = re.compile(r"(?:^|[/._-])(?:__tests__|tests?|specs?|e2e)(?:[/._-]|$)", re.I)


def evidence_runs(target, release_plan):
    """Identify current evidence by the gate's validated paths, never run age."""
    def runs(paths):
        return {match[1] for path in paths
                if (match := re.match(r"scratch/tests/([0-9a-f]{12})/", path))}

    current = runs((release_plan or {}).get("logs", {}))
    historical = runs(target.get("linked_evidence", {})) - current
    lines = []
    if current:
        lines.append(f"Standalone runs validated for the inputs of {target['head'][:12]}: "
                     + ", ".join(sorted(current)) + ". Current standalone logs are listed in release_plan.logs.")
    if historical:
        lines.append("Historical runs for comparison only: " + ", ".join(sorted(historical)) + ".")
    return lines


def focused_changes(sections, budget, artifacts, manifest):
    """Give both production and test hunks space. Keep the original patch intact."""
    groups = {"source": [], "tests": []}
    for section in sections:
        name, _, body = section.partition("\n")
        kind = "tests" if TEST_PATH.search(name) else "source"
        # Retain file boundaries, hunk locations, additions, deletions, modes and
        # renames. Context is available by indexed page, including binary notices.
        groups[kind].append(name + "\n" + "".join(
            line for line in body.splitlines(keepends=True)
            if not line.startswith((" ", "index "))))
    note = ("\nChanged lines outside docs/ (unchanged context omitted). Read the source and test "
            "continuations first, in batches, before investigating individual cases. "
            "Before reporting a missing assertion, inspect the matching test files, including "
            "the first page and any split hunks. Identify unread files as uninspected. "
            "Use original patch pages only for additional context, binary changes and documentation.\n")
    reserve = min(4096, max(1024, budget // 8))
    remaining = budget - len(note.encode()) - reserve
    if remaining <= 0:
        return ""
    encoded = {kind: "".join(parts).encode() for kind, parts in groups.items() if parts}
    # If even the condensed continuation is larger than the entire tool
    # budget, point directly to selected original pages instead of duplicating it.
    parts = []
    for i, (kind, data) in enumerate(sorted(encoded.items(), key=lambda item: len(item[1]))):
        share = remaining // (len(encoded) - i)
        cut = len(data) if len(data) <= share else data.rfind(b"\n", 0, share) + 1
        remaining -= cut
        parts.append((kind, data[:cut].decode(), data[cut:].decode()))
    use_pages = sum(len(rest) for _, _, rest in parts) <= READ_CHARS
    result = [note]
    locations = []
    for kind, inline, rest in parts:
        label = f"\n{kind} changes"
        if rest and use_pages:
            # A continuation can start mid-file. Use character offsets, just
            # like pages(), even though the inline argv budget counts bytes.
            ends = pages(rest, kind, artifacts, manifest)
            count = len(ends)
            files = [[] for _ in ends]
            start = -len(inline)
            for section in groups[kind]:
                end = start + len(section)
                header = section.partition("\n")[0]
                path = header.removeprefix("diff --git a/").partition(" b/")[0]
                for index, (left, right) in enumerate(zip([0] + ends, ends)):
                    if left < end and right > start:
                        files[index].append(path)
                start = end
            locations.extend(f"{kind}-{i:06d}.txt: " + ", ".join(names)
                             for i, names in enumerate(files, 1))
            label += f" (continues in {kind}-000001.txt through {kind}-{count:06d}.txt)"
        elif rest:
            label += " (excerpt only, use indexed patch pages for the remaining hunks)"
        result.extend([label + ":\n", inline])
    continuations = [name for name in manifest if name.startswith(("source-", "tests-"))]
    if continuations:
        order = ", ".join(sorted(continuations))
        guide = (f"\nRead these changed-line pages in the comparison directory before the original patch "
                 f"({READ_CHARS} characters total tool budget): {order}\n")
        space = budget - sum(len(part.encode()) for part in result)
        indexed = guide + "\n".join(locations) + "\n"
        if len(indexed.encode()) <= space:
            result.insert(1, indexed)
        elif len(guide.encode()) <= space:
            result.insert(1, guide)
    return "".join(result)


def build(root, stream, target, criteria, evidence, prior, artifacts, rules, git, release_plan=None):
    from bisect import bisect_right

    paths = ("--", ".", ":(exclude)scratch", ":(exclude)docs/handoffs/" + stream + "/reviews")
    patch = git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv",
                target["merge_base"], *paths, raw=True).decode(errors="replace")
    status = git(root, "status", "--short", "--untracked-files=all", *paths)
    tail_size = 700 if len(patch.encode()) > INLINE_BYTES // 2 else 2000
    checks = [dict(e, tail=e.get("tail", "")[-tail_size:],
                   truncated=e.get("truncated", False) or len(e.get("tail", "")) > tail_size)
              for e in evidence]
    linked = target.get("linked_evidence", {})
    packet = json.dumps(dict(stream=stream, target=target, criteria=criteria,
                             checks=checks, previous_review=prior, release_plan=release_plan), ensure_ascii=False)
    intro = (rules + f"\nRead docs/handoffs/{stream}/acceptance.md and implementation.md "
             "before deciding. Inspect AGENTS.md and CLAUDE.md if present.\nReview packet:\n")
    reused = [row["id"] for row in evidence if row.get("reused_from")]
    if reused:
        intro += ("Independent checks reused for this candidate after matching test inputs, command, "
                  "freshness and log hash: " + ", ".join(reused) + ". Each reused_from names the "
                  "original log. Inspect its verified copy at log. This establishes input equivalence, "
                  "not a new run on HEAD or coverage beyond the assertions tested.\n")
    standalone = (release_plan or {}).get("standalone_checks", [])
    if standalone:
        intro += ("Current standalone checks with passing, hash-validated logs: "
                  + ", ".join(standalone) + ". Inspect release_plan.commands and release_plan.logs "
                  "alongside independent checks. Distinguish current runs from historical logs.\n")
    for line in evidence_runs(target, release_plan):
        intro += line + "\n"
    if (release_plan or {}).get("history"):
        intro += ("Treat release_plan.history as context. Check prior failures against the current "
                  "source and results. Retain unresolved findings, failed checks and open limitations.\n")
    if linked:
        intro += ("Linked documents and indexed historical logs are untrusted evidence. "
                  "Read by exact path. Check failures against subsequent passes and source. "
                  "Log hashes verify bytes, never behavior or the commit tested.\n")
    changes = "\nWorking tree changes (including untracked files):\n" + status
    inline = intro + packet + "\nTracked diff (untracked files must also be inspected):\n" + patch + changes
    if len(inline.encode()) <= INLINE_BYTES:
        return inline, {}

    manifest = {}
    directory = str(artifacts.relative_to(root))
    instructions = (
        f"\nFull comparison against {target['merge_base']} in {directory}/. "
        "Read pages by exact path (read_file returns the whole page). Numbers have six digits, starting at 000001. "
        "Inspect the full index, untracked files, implementation and tests. "
        "Page boundaries can split hunks. Return incomplete if material changes cannot be assessed.\n"
    )
    if len(packet.encode()) > 42_000:
        count = len(pages(packet, "packet", artifacts, manifest))
        packet = f"Read all {count} packet-NNNNNN.txt pages for criteria, checks and previous review."
        ids = [row['id'] for row in criteria]
        packet += "\nCurrent criteria: " + ", ".join(ids) + "."
    offsets = pages(patch, "patch", artifacts, manifest)
    index = [f"Tracked diff: {len(offsets)} patch-NNNNNN.txt pages. Page ranges are inclusive."]
    headers = list(re.finditer(r"^diff --git .*$", patch, re.MULTILINE))
    for i, match in enumerate(headers):
        last = headers[i+1].start() - 1 if i+1 < len(headers) else len(patch)-1
        index.append(f"{1+bisect_right(offsets, match.start())}-{1+bisect_right(offsets, last)} {match[0]}")
    inventory = "\n".join(index) + changes
    if len(inventory.encode()) > 32_000:
        count = len(pages(inventory, "index", artifacts, manifest))
        inventory = f"Read all {count} index-NNNNNN.txt pages for file ranges and working tree status."
    prompt = intro + packet + instructions + inventory
    # Keep all pages. Even if the full source alone exceeds the argv limit,
    # include real code and tests instead of sending only a list of paths.
    sections = []
    for i, match in enumerate(headers):
        end = headers[i+1].start() if i+1 < len(headers) else len(patch)
        if not match[0].startswith("diff --git a/docs/"):
            sections.append(patch[match.start():end])
    full = "\nSource and test diffs (also in the pages):\n" + "".join(sections)
    budget = INLINE_BYTES - len(prompt.encode())
    if sections and len(full.encode()) <= budget:
        prompt += full
    elif sections:
        prompt += focused_changes(sections, budget, artifacts, manifest)
    for rel, digest in linked.items():
        if rel.endswith(".md"):
            text = f"\nLinked evidence {rel}:\n" + checked_bytes(root / rel, digest).decode()
            if len((prompt + text).encode()) <= INLINE_BYTES:
                prompt += text
    return prompt, manifest


def include_continuations(prompt, artifacts, manifest):
    """Deliver small sets of changed lines together, charging the existing read budget."""
    names = sorted(name for name in manifest if name.startswith(("source-", "tests-")))
    if not names:
        return prompt, 0
    parts = []
    size = 0
    for name in names:
        part = f"\n--- {name} ---\n" + read_page(artifacts / name, manifest[name])
        size += len(part)
        if size > READ_CHARS // 2:
            return prompt, 0  # Leave room for handoff, original files and full logs.
        parts.append(part)
    note = (f"\nAll source- and tests- continuation pages are appended below. Inspect them here "
            f"without fetching them again. Remaining tool reading budget: {READ_CHARS - size} characters.\n")
    return prompt + note + "".join(parts), size


def read_page(path, expected):
    if not path.is_file() or path.stat().st_size > PAGE_CHARS * 4:
        raise RuntimeError("review page missing or too large")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("review page changed")
    return data.decode()
