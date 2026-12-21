"""Keep reviewer argv small without changing the merge base or omitting hunks."""

import hashlib
import json
import re

INLINE_BYTES = 90_000
PAGE_CHARS = 16_000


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


def build(root, stream, target, criteria, evidence, prior, artifacts, rules, git):
    from bisect import bisect_right

    paths = ("--", ".", ":(exclude)scratch", ":(exclude)docs/handoffs/" + stream + "/reviews")
    patch = git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv",
                target["merge_base"], *paths, raw=True).decode(errors="replace")
    status = git(root, "status", "--short", "--untracked-files=all", *paths)
    checks = [dict(e, tail=e.get("tail", "")[-2000:],
                   truncated=e.get("truncated", False) or len(e.get("tail", "")) > 2000)
              for e in evidence]
    packet = json.dumps(dict(stream=stream, target=target, criteria=criteria,
                             checks=checks, previous_review=prior), ensure_ascii=False)
    intro = (rules + f"\nRead docs/handoffs/{stream}/acceptance.md and implementation.md "
             "before deciding. Inspect AGENTS.md and CLAUDE.md if present.\nReview packet:\n")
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
    return intro + packet + instructions + inventory, manifest


def read_page(path, expected):
    if not path.is_file() or path.stat().st_size > PAGE_CHARS * 4:
        raise RuntimeError("review page missing or too large")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("review page changed")
    return data.decode()
