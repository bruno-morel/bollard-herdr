"""Keep reviewer argv small without changing the merge base or omitting hunks."""

import hashlib
import json
import re
from pathlib import Path

INLINE_BYTES = 90_000
PAGE_CHARS = 16_000


# Only named, non-ignored Markdown from this handoff and explicitly
# hash-addressed historical runner output belong to the review packet.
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
    if not links:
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
        "Inspect the full index, relevant patch pages, untracked files and tests. "
        "Page boundaries can split hunks. Return incomplete if material changes cannot be assessed.\n"
    )
    if len(packet.encode()) > 42_000:
        count = len(pages(packet, "packet", artifacts, manifest))
        packet = f"Read all {count} packet-NNNNNN.txt pages for criteria, checks and previous review."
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
    # Keep all pages. Use spare argv space for source and tests first, even
    # when large handoff/config rewrites pushed the comparison over the limit.
    sections = []
    for i, match in enumerate(headers):
        end = headers[i+1].start() if i+1 < len(headers) else len(patch)
        if not match[0].startswith("diff --git a/docs/"):
            sections.append(patch[match.start():end])
    excerpts = [("\nSource and test diffs (also in the pages):\n", "".join(sections))]
    for rel, digest in linked.items():
        if rel.endswith(".md"):
            excerpts.append((f"\nLinked evidence {rel}:\n", checked_bytes(root / rel, digest).decode()))
    for label, text in excerpts:
        if text and len((prompt + label + text).encode()) <= INLINE_BYTES:
            prompt += label + text
    return prompt, manifest


def read_page(path, expected):
    if not path.is_file() or path.stat().st_size > PAGE_CHARS * 4:
        raise RuntimeError("review page missing or too large")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("review page changed")
    return data.decode()
