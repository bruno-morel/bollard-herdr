"""Bounded public photo research downloads for a stream's ignored scratch."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import stat
import time
from urllib.parse import unquote, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

LIMIT = 16 * 1024 * 1024


def check_url(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    flickr = (parts.netloc in ("www.flickr.com", "flickr.com")
             and re.fullmatch(r"/photos/[a-zA-Z0-9_@-]+/[0-9]+/?", parts.path))
    if (parts.scheme != "https" or parts.query or parts.fragment
            or re.search(r"[\\\x00-\x1f\x7f]", path)
            or any(component in (".", "..") for component in path.split("/"))
            or not ((parts.netloc == "commons.wikimedia.org" and path.startswith(("/wiki/File:", "/wiki/Category:")))
                    or (parts.netloc == "upload.wikimedia.org" and path.startswith("/wikipedia/commons/"))
                    or flickr)):
        raise ValueError("Expected a Wikimedia Commons resource or public Flickr photo page")


class ResearchRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_args(args):
    url = output = None
    follow = False
    timeout = 15
    it = iter(args)
    for arg in it:
        if arg in ("-o", "--output") and output is None:
            output = next(it, "")
        elif arg == "--max-time":
            value = next(it, "")
            if not re.fullmatch(r"[1-9][0-9]?", value) or int(value) > 30:
                raise ValueError("Use a download timeout of 1–30 seconds")
            timeout = int(value)
        elif re.fullmatch(r"-[fsSL]+", arg):
            follow |= "L" in arg
        elif url is None and arg.startswith("https://"):
            check_url(arg)
            url = arg
        else:
            raise ValueError("Use the normal approval flow for these curl arguments")
    if not url or not output:
        raise ValueError("A supported photo URL and a scratch output file are required")
    return url, output, follow, timeout


def scratch_destination(stream, cwd, output):
    dest = (cwd / output).relative_to(stream.root)
    if (len(dest.parts) < 2 or dest.parts[0] != "scratch"
            or any(part.startswith(".") for part in dest.parts)
            or dest.suffix.lower() not in (".html", ".htm", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg")):
        raise ValueError("Choose a page or image file under this stream's scratch directory")
    return dest


@contextmanager
def scratch_output(stream, cwd, output):
    dest = scratch_destination(stream, cwd, output)
    # Pin each directory before descending. Never follow a replaced scratch
    # directory, and publish a complete file atomically on the pinned parent.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(stream.root, flags)
    temp = ".bollard-download-" + secrets.token_hex(12)
    try:
        for component in dest.parts[:-1]:
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        try:
            mode = os.stat(dest.name, dir_fd=directory, follow_symlinks=False).st_mode
            if not stat.S_ISREG(mode):
                raise ValueError("Scratch output must be a regular file")
        except FileNotFoundError:
            pass
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                yield handle
            os.replace(temp, dest.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temp, dir_fd=directory)
            except FileNotFoundError:
                pass
    finally:
        os.close(directory)


def download(stream, cwd, args, git, *, check_only=False, capture=None):
    url, output, follow, timeout = download_args(args)
    dest = scratch_destination(stream, cwd, output)
    # Git check-ignore also rejects paths already tracked in the worktree.
    git(stream.root, "check-ignore", "--", str(dest))
    if check_only:
        return
    opener = build_opener(ProxyHandler({}), ResearchRedirect() if follow else NoRedirect())
    request = Request(url, headers={"User-Agent": "Bollard-Herdr/1.0 (public photo research)"})
    total = 0
    deadline = time.monotonic() + timeout
    with scratch_output(stream, cwd, output) as handle:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                raise ValueError("Expected a complete photo research response")
            while True:
                chunk = response.read1(65536)
                if time.monotonic() > deadline:
                    raise ValueError("Photo research download timed out")
                if not chunk:
                    break
                total += len(chunk)
                if total > LIMIT:
                    raise ValueError("Photo research download exceeds 16 MiB")
                handle.write(chunk)
                if capture is not None:
                    capture.extend(chunk)
    return f"{total} bytes saved to {dest}"
