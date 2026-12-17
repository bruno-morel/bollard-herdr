"""Read-only Git queries for an opted-in linked worktree."""
import os
from pathlib import Path
import re
import subprocess


# Git can consult repository settings and attributes even for a local read.
# Confine the binary to this checkout and its shared Git metadata. No child
# programs, optional index writes, or network access.
PROFILE = """(version 1)(deny default)(import "system.sb")
(allow process-exec file-read* file-map-executable (literal (param "BIN")))
(allow file-read* (subpath (param "ROOT")) (subpath (param "COMMON")) (literal "/dev/null"))
(allow file-read-metadata)(allow sysctl-read)"""

STATS = {"--stat", "--shortstat", "--numstat", "--name-only", "--name-status", "--summary"}
HISTORY = STATS | {"--oneline", "--decorate", "--no-decorate", "--graph", "--all", "--branches",
                   "--tags", "--remotes", "--first-parent", "--merges", "--no-merges", "--reverse",
                   "--no-patch", "-s", "-p", "--patch", "--date-order", "--topo-order", "--abbrev-commit"}
FLAGS = {
    "ls-files": {"-c", "--cached", "-s", "--stage", "-m", "--modified", "-d", "--deleted",
                 "-o", "--others", "--exclude-standard", "--full-name", "--deduplicate"},
    "ls-tree": {"-r", "-d", "-t", "-l", "--name-only", "--name-status", "--full-tree"},
    "log": HISTORY, "show": HISTORY,
    "diff": STATS | {"--cached", "--staged", "--check", "--no-renames", "--no-color", "--patch", "-p"},
    "status": {"-s", "-b", "-sb", "-bs", "-uno", "-uall", "--short", "--branch", "--porcelain",
               "--porcelain=v1", "--porcelain=v2", "--untracked-files=no", "--untracked-files=all"},
    "branch": {"--list", "-l", "-a", "-r", "--all", "--remotes", "--show-current", "--no-color", "-v", "-vv"},
    "rev-parse": {"--short", "--verify", "--abbrev-ref", "--show-toplevel", "--is-inside-work-tree"},
}
REF = r"[A-Za-z0-9][A-Za-z0-9_/-]*(?:\.[A-Za-z0-9_-]+)*(?:[~^][0-9]{0,4})*"


def arguments(stream, cwd, args, git_query):
    if args[:1] == ["--no-pager"]:
        args = args[1:]
    if not args:
        raise ValueError("Expected a Git query")
    verb, rest = args[0], args[1:]
    if verb == "ls":
        try:
            alias = git_query(stream.root, "config", "--get", "alias.ls")
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 1:
                raise
        else:
            if alias != "ls-files":
                raise ValueError("This git ls alias needs normal approval")
        verb = "ls-files"
    if verb not in FLAGS:
        raise ValueError("Use normal approval for this Git operation")
    flags, refs, paths = [], [], []
    after_separator = False
    words = iter(rest)
    for word in words:
        if not after_separator and word == "--":
            after_separator = True
        elif not after_separator and word in FLAGS[verb]:
            flags.append(word)
        elif not after_separator and verb in {"log", "show"} and re.fullmatch(
                r"(?:-[1-9][0-9]{0,3}|-n[1-9][0-9]{0,3}|--max-count=[1-9][0-9]{0,3})", word):
            flags.append(word)
        elif not after_separator and verb in {"log", "show"} and word in {"-n", "--max-count"}:
            count = next(words, "")
            if not re.fullmatch("[1-9][0-9]{0,3}", count):
                raise ValueError("Invalid commit count")
            flags.extend([word, count])
        elif (after_separator or verb in {"ls-files", "status"}) and verb not in {"branch", "rev-parse"}:
            if (not word or word.startswith(("-", "/", ":")) or not word.isprintable() or
                    any(p.casefold() in {"..", ".git"} for p in Path(word).parts)
                    or not (cwd / word).resolve().is_relative_to(stream.root)):
                raise ValueError("Use a worktree-relative Git path")
            paths.append(word)
        elif not after_separator and verb in {"log", "show", "diff", "ls-tree", "rev-parse"} and re.fullmatch(
                REF + r"(?:\.{2,3}" + REF + r")?", word):
            refs.append(word)
        else:
            raise ValueError("Use normal approval for this Git argument")
    if verb == "rev-parse" and not refs and not ({"--show-toplevel", "--is-inside-work-tree"} & set(flags)):
        raise ValueError("Expected a revision or repository query")
    if verb in {"log", "show", "diff"}:
        flags += ["--no-ext-diff", "--no-textconv"]
    return [verb, *flags, *refs, *(["--", *paths] if paths or after_separator else [])]


def read(stream, cwd, args, git_query, execute, check_only, pipe_limit):
    if cwd != stream.root and Path(git_query(cwd, "rev-parse", "--absolute-git-dir")).resolve() != stream.admin:
        raise ValueError("Git directory belongs to a different checkout")
    query = arguments(stream, cwd, args, git_query)
    # Use the installed Apple binary directly; /usr/bin/git is an xcrun shim.
    binary = next((p for p in ("/Library/Developer/CommandLineTools/usr/bin/git",
                               "/Applications/Xcode.app/Contents/Developer/usr/bin/git") if os.access(p, os.X_OK)), None)
    if not binary or not os.access("/usr/bin/sandbox-exec", os.X_OK):
        raise ValueError("Isolated Git reads are unavailable on this host")
    if check_only:
        return
    argv = ["/usr/bin/sandbox-exec", "-D", "BIN=" + binary, "-D", "ROOT=" + str(stream.root),
            "-D", "COMMON=" + str(stream.common), "-p", PROFILE, binary, "--no-pager", "--no-optional-locks",
            "--git-dir=" + str(stream.admin), "--work-tree=" + str(stream.root),
            "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "log.showSignature=false",
            "-c", "format.pretty=medium", "-c", "color.ui=false", *query]
    return execute(argv, cwd, max_bytes=pipe_limit or 65536, require_complete=pipe_limit is not None,
                   env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "LC_ALL": "C",
                                  "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                                  "GIT_ATTR_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})
