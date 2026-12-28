"""Deterministic Work/Studio change map and a model-free asset smoke check."""
from collections import Counter
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

RANK = {"low": 0, "medium": 1, "high": 2}
LEVEL = {"low": "quick", "medium": "feature", "high": "release"}
REVIEW = {"low": "Focused local checks", "medium": "Independent review",
          "high": "Independent review and technical owner handoff"}
ASSETS = {".md", ".txt", ".rst", ".css", ".html", ".htm", ".png", ".jpg", ".jpeg",
          ".webp", ".gif", ".avif", ".ico", ".woff", ".woff2"}
CODE = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".svelte", ".vue"}
INFRA = {".github", ".githooks", ".gitlab", ".husky", "ci", "config", "configs", "deploy",
         "deployment", "infra", "docker", ".circleci", "workflows", "hooks-ci"}
DATA = {"data", "database", "db", "seeds", "seed", "fixtures-data", "supabase"}
SENSITIVE = {"auth", "authorization", "permissions", "security", "identity", "payments", "billing", "privacy"}
CONTROL = re.compile(r"^(?:dockerfile|containerfile|(?:docker-)?compose(?:\.|$)|\.?eslint|\.?prettier|"
                     r"\.env(?:\.|$)|\.git(?:modules|attributes|ignore)$|\.dockerignore$|\.npmrc$|"
                     r"package(?:-lock)?\.json$|composer\.(?:json|lock)$|(?:pnpm|yarn|bun|npm|poetry).*lock|"
                     r"requirements.*\.txt$|pyproject\.toml$|tsconfig.*\.json$|makefile$|jenkinsfile$)")
ACTIVE = re.compile(rb"<\s*(?:script|iframe|object|embed)\b|\bon[a-z]+\s*=|javascript\s*:|<\?php", re.I)


def classify(name, action, *, special=False, active=False):
    """Return the floor before declared behavior, policy and release overrides."""
    path = Path(name.lower())
    parts, base, suffix = set(path.parts[:-1]), path.name, path.suffix
    if special:
        return "high", "special file or executable mode"
    if (parts & INFRA or CONTROL.match(base) or ".config." in base or base.endswith(".lock")
            or base.endswith(".dockerfile") or base.startswith(".gitlab-ci")):
        return "high", "CI, dependencies or configuration"
    if parts & SENSITIVE or (suffix not in ASSETS and re.search(
            r"(^|[._-])(auth|security|privacy|permissions|payment|billing|identity)([._-]|$)", base)):
        return "high", "sensitive boundary"
    if parts & {"migration", "migrations"} or suffix == ".sql":
        return "high", "migration or SQL"
    if parts & {"storage", "uploads"}:
        if action == "D":
            return "high", "storage deletion"
        if suffix in ASSETS or suffix in {".csv", ".json", ".tsv"}:
            return "low", "storage content"
        return "medium", "storage implementation"
    if parts & DATA:
        return ("medium", "data addition") if action == "A" else ("high", "data change or deletion")
    if suffix in ASSETS:
        return ("medium", "active markup") if active else ("low", "assets")
    if action == "D":
        return "medium", "code or unknown file removed"
    if suffix == ".php":
        if parts & {"templates", "views"} or base.endswith(".blade.php"):
            return "low", "PHP template"
        return "medium", "PHP backend"
    if (parts & {"server", "backend", "api", "services"} or ".server." in base
            or base.startswith(("+server.", "hooks.", "service-worker."))
            or (base.startswith(("+page.", "+layout.")) and suffix != ".svelte")):
        return "medium", "server or SvelteKit"
    if suffix in CODE:
        if parts & {"stores", "state", "contracts"}:
            return "medium", "shared behavior"
        return "low", "front end"
    if suffix in {".json", ".csv", ".tsv"}:
        return ("medium", "data addition") if action == "A" else ("high", "data change or deletion")
    return "medium", "other code or unknown input"


def _base(api, root, stream):
    review = api.config_path(root, stream)
    ref = None
    if review.is_file():
        if review.stat().st_size > 256000:
            raise RuntimeError("Review inputs too large to determine base")
        data = api.read(review)
        if not isinstance(data, dict):
            raise RuntimeError("Invalid review inputs")
        ref = data.get("base")
    if not ref or ref == "SET_BASE_BRANCH":
        try:
            ref = api.git(root, "symbolic-ref", "refs/remotes/origin/HEAD")
        except RuntimeError:
            ref = next((name for name in ("refs/heads/main", "refs/heads/master")
                        if api.git(root, "branch", "--list", name.split("/")[-1])), None)
    if (not isinstance(ref, str) or ref in {"HEAD", "codex/"+stream, "refs/heads/codex/"+stream}
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]*", ref)):
        raise RuntimeError("No reliable comparison base")
    commit = api.git(root, "rev-parse", "--verify", ref+"^{commit}")
    return ref, api.git(root, "merge-base", commit, "HEAD")


def changes(git, root, base):
    # Compare the *combined* candidate to its fork point. Splitting renames into
    # deletion + addition retains the risk of the old path. NULs protect names.
    raw = git(root, "diff", "--raw", "--no-renames", "--no-ext-diff", "--no-textconv",
              "--ignore-submodules=none", "-z", base, "--", raw=True).split(b"\0")[:-1]
    if len(raw) % 2:
        raise RuntimeError("Unexpected Git change inventory")
    result = {}
    for meta, name in zip(raw[::2], raw[1::2]):
        old, new, _, _, action = meta[1:].split()
        special = (action not in (b"A", b"M", b"D") or
                   any(mode not in (b"000000", b"100644") for mode in (old, new)))
        result[os.fsdecode(name)] = (action.decode(), special)
    # A staged change can be masked by an inverse unstaged edit. The next
    # commit would still contain it. Include both views and take the higher risk.
    staged = git(root, "diff", "--cached", "--raw", "--no-renames", "--no-ext-diff",
                 "--no-textconv", "--ignore-submodules=none", "-z", base, "--", raw=True).split(b"\0")[:-1]
    for meta, name in zip(staged[::2], staged[1::2]):
        old, new, _, _, status = meta[1:].split()
        path = os.fsdecode(name)
        if path not in result or status.decode() != result[path][0] or any(
                m not in (b"000000", b"100644") for m in (old, new)):
            result[path] = (status.decode(), True)
    for raw_name in git(root, "ls-files", "--others", "--exclude-standard", "-z", raw=True).split(b"\0"):
        if not raw_name:
            continue
        name = os.fsdecode(raw_name)
        mode = (root/name).lstat().st_mode
        if name in result:  # staged deletion with an untracked replacement
            result[name] = ("M", True)
        else:
            result[name] = ("A", not stat.S_ISREG(mode) or bool(mode & 0o111))
    return result


def _scratch_only(api, root, base, action):
    """Only the two exact suffixes written by the Work/Studio controllers."""
    if action not in ("A", "M"):
        return False
    previous = b"" if action == "A" else api.git(root, "show", base+":.gitignore", raw=True)
    current = api.safe(root, ".gitignore").read_bytes()
    allowed = [previous + b"\n# " + message + b"\n/scratch/\n" for message in
               (b"Temporary review evidence", b"Temporary and large generated assets")]
    if current not in allowed:
        return False
    if api.git(root, "ls-files", "--stage", "--", ".gitignore"):
        staged = api.git(root, "show", ":.gitignore", raw=True)
        if staged not in (previous, current):
            return False
    return True


def inspect(api, root, stream):
    try:
        ref, base = _base(api, root, stream)
        groups = Counter()
        examples = {}
        for name, (action, special) in sorted(changes(api.git, root, base).items()):
            if not special and (api.E.metadata(name, stream) or
                    (name.startswith(f"docs/handoffs/{stream}/reviews/") and Path(name).suffix in (".md", ".json"))):
                continue
            if name == f"docs/handoffs/{stream}/branch.txt" and not special and action == "A":
                if api.safe(root, name).read_bytes() == ("codex/" + stream + "\n").encode():
                    continue
            if name == ".gitignore" and not special and _scratch_only(api, root, base, action):
                continue
            active = False
            if not special and action != "D" and Path(name).suffix.lower() in {".htm", ".html"}:
                path = api.safe(root, name)
                active = path.stat().st_size > 2_000_000 or bool(ACTIVE.search(path.read_bytes()))
                if not active and api.git(root, "ls-files", "--stage", "-z", "--", ":(literal)"+name, raw=True):
                    active = bool(ACTIVE.search(api.git(root, "show", ":"+name, raw=True)))
            risk, reason = classify(name, action, special=special, active=active)
            if reason == "migration or SQL" and action == "A" and name.lower().endswith(".php"):
                # PHP scaffold and disabled flag exceptions require proof.
                # Never infer a safe migration just from its filename.
                path = api.safe(root, name)
                if path.stat().st_size < 64000:
                    raw = path.read_bytes()
                    inactive = re.fullmatch(rb"\s*<\?php\s+(?:return\s+false\s*;\s*)?(?:\?>\s*)?", raw)
                    if inactive and not api.git(root, "diff", "--no-ext-diff", "--no-textconv",
                                                "--name-only", "--", ":(literal)"+name, raw=True):
                        risk, reason = "low", "empty PHP migration or inactive flag"
            groups[risk, reason] += 1
            examples.setdefault((risk, reason), name)
        if not groups:
            return dict(risk=None, base=base, ref=ref, reason="No product changes", groups=[])
        rows = [dict(risk=r, rule=k, count=groups[r,k], example=examples[r,k])
                for r,k in sorted(groups, key=lambda k: (-RANK[k[0]], k[1]))]
        risk = rows[0]["risk"]
        return dict(risk=risk, base=base, ref=ref, groups=rows, reason=rows[0]["rule"],
                    assets=all(row["rule"] == "assets" for row in rows),
                    review=REVIEW[risk])
    except (RuntimeError, ValueError, OSError) as exc:
        return dict(risk=None, groups=[], reason=str(exc) or "Cannot establish the comparison base", unknown=True)


def asset_check(base):
    return dict(id="bollard-assets", kind="static", timeout=30,
                revision=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                argv=[sys.executable, "-I", str(Path(__file__).resolve()), "--assets", base])


def _check_bytes(f, name, suffix):
    header = f.read(64)
    if suffix in {".md", ".txt", ".rst", ".html", ".htm", ".css"}:
        f.seek(0)
        for line in f:
            if b"\0" in line or line.startswith((b"<<<<<<< ", b">>>>>>> ")):
                raise RuntimeError("Binary text or unresolved conflict: " + name)
            line.decode("utf-8")
    else:
        signature = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff",
                     ".gif": b"GIF8", ".ico": b"\0\0\1\0", ".woff": b"wOFF", ".woff2": b"wOF2",
                     ".webp": b"RIFF", ".avif": b""}
        if (len(header) < 12 or not header.startswith(signature[suffix])
                or (suffix == ".webp" and header[8:12] != b"WEBP")
                or (suffix == ".avif" and b"ftypavi" not in header)):
            raise RuntimeError("Invalid asset header: " + name)


def smoke(base):
    """Inspect local bytes only. No browser, hooks, package installs or network."""
    if not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise RuntimeError("Invalid asset baseline")
    root = Path.cwd()
    def git(root, *args, raw=False):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), *args])
    # Check the indexed version too for partial staging. Ordinary staged
    # files with identical bytes on disk need no extra reads.
    def changed(*args):
        return set(git(root, "diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--name-only",
                       "-z", "--diff-filter=AM", *args, "--").split(b"\0"))
    partial = changed() & changed("--cached", base)
    count = 0
    for name, (action, special) in changes(git, root, base).items():
        suffix = Path(name).suffix.lower()
        if suffix not in ASSETS or action == "D":
            continue
        path = root / name
        if special or not path.resolve().is_relative_to(root) or not path.is_file():
            raise RuntimeError("Unexpected asset type: " + name)
        with path.open("rb") as f:
            _check_bytes(f, name, suffix)
        if os.fsencode(name) in partial:
            _check_bytes(io.BytesIO(git(root, "show", ":" + name)), name, suffix)
        count += 1
    for view in ([], ["--cached"]):
        subprocess.run(["git", "--no-optional-locks", "diff", *view, "--check", "--no-ext-diff",
                        "--no-textconv", base, "--"], check=True)
    print(f"Checked Git diff and {count} changed text/image/font files.")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3 or sys.argv[1] != "--assets":
            sys.exit("Expected --assets and a comparison commit")
        smoke(sys.argv[2])
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
