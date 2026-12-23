#!/usr/bin/env python3
"""Install a verified HCOM release in Bollard's private, versioned directory."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import sys
import tarfile

from install import atomic_write

sys.path.insert(0, str(Path(__file__).resolve().parent/"bin"))
from repo_hcom import VERSION, binary

# GitHub release asset digests, https://github.com/aannoo/hcom/releases/tag/v0.7.31
ASSETS = {
    "arm64": ("aarch64", "4796a1c1c139453c792b802c10163f15037f2ce382920599689e7eb1aad74de1"),
    "x86_64": ("x86_64", "227fbc53a0b53e813c10232bd509e5c69d74a87be944e61883d89bb1daa996ae"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() not in ASSETS:
        parser.error("This installer supports Intel and Apple Silicon Macs")
    arch, digest = ASSETS[platform.machine()]
    release = "hcom-"+arch+"-apple-darwin"
    if not args.archive:
        print(f"https://github.com/aannoo/hcom/releases/download/v{VERSION}/{release}.tar.gz")
        print("SHA256", digest)
        return
    target = binary().parent
    if target.resolve() != target:
        parser.error("Refusing a redirected installation directory")
    with args.archive.open("rb") as source:
        if hashlib.sha256(source.read()).hexdigest() != digest:
            parser.error("HCOM release digest mismatch")
        source.seek(0)
        with tarfile.open(fileobj=source, mode="r:gz") as archive:
            for name, mode in (("LICENSE", 0o600), ("hcom", 0o700)):
                path = target/name
                data = archive.extractfile(release+"/"+name).read()
                if path.is_symlink() or (path.exists() and path.read_bytes() != data):
                    parser.error("Refusing to overwrite a different file at "+str(path))
                if args.apply and not path.exists():
                    atomic_write(path, data, mode)
    if args.apply and not os.access(binary(), os.X_OK):
        parser.error("The installed HCOM file is not executable")
    print("Installed" if args.apply else "Verified archive for", binary())


if __name__ == "__main__":
    main()
