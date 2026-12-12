"""Pin an upstream wheel after checking its release checksum and source tag."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

from packaging.version import Version

UPSTREAM = "Shavindra/shacl-py"
LOCK = Path("reader/shacl-py.json")


def candidate(releases, current):
    available = []
    for value, files in releases.items():
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:b\d+)?", value):
            continue
        version = Version(value)
        if version < current or not any(
            f["filename"].endswith("-py3-none-any.whl") and not f["yanked"]
            for f in files
        ):
            continue
        if not version.is_prerelease or (
            current.is_prerelease and version.release == current.release
        ):
            available.append(version)
    return max(available, default=None)


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def pin(version, files):
    tag = "v" + str(version).replace("b", "-beta.")
    name = f"shacl_py-{version}-py3-none-any.whl"
    [wheel] = [f for f in files if f["filename"] == name and not f["yanked"]]
    digest = wheel["digests"]["sha256"]
    revision = gh("api", f"repos/{UPSTREAM}/git/ref/tags/{tag}", "--jq", ".object.sha")
    sums = gh("release", "download", tag, "-R", UPSTREAM, "-p", "SHA256SUMS", "-O", "-")
    if (
        not re.fullmatch(r"[a-f0-9]{40}", revision)
        or f"{digest}  {name}" not in sums.splitlines()
    ):
        raise SystemExit("PyPI wheel differs from the tagged GitHub release")
    if not wheel["url"].startswith("https://files.pythonhosted.org/"):
        raise SystemExit("Unexpected wheel host")
    with urlopen(wheel["url"], timeout=60) as response:
        if hashlib.sha256(response.read()).hexdigest() != digest:
            raise SystemExit("Downloaded wheel has the wrong hash")
    return {"version": str(version), "revision": revision, "sha256": digest}


def stage(saved, destination, revision=None):
    """Build the exact preflight source or download the locked PyPI wheel."""
    destination.mkdir(parents=True, exist_ok=True)
    ref = revision or (saved["revision"] if saved.get("candidate") else None)
    if ref:
        if os.environ.get("GITHUB_REF") == "refs/heads/main":
            raise SystemExit("Installers on main require a published wheel")
        if not re.fullmatch(r"[a-f0-9]{40}", ref):
            raise SystemExit("A candidate requires a full commit SHA")
        with tempfile.TemporaryDirectory() as work:
            for args in [
                ["init", "-q"],
                ["fetch", "-q", "--depth=1", f"https://github.com/{UPSTREAM}.git", ref],
                ["-c", "core.autocrlf=false", "checkout", "-q", "--detach", ref],
            ]:
                subprocess.run(["git", "-C", work, *args], check=True)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "build",
                    "--no-isolation",
                    "--wheel",
                    "--outdir",
                    str(destination.resolve()),
                    work,
                ],
                check=True,
            )
    else:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--no-deps",
                "--dest",
                str(destination),
                f"shacl-py=={saved['version']}",
            ],
            check=True,
        )
    [wheel] = destination.glob("*.whl")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if not revision and (
        digest != saved["sha256"]
        or wheel.name != f"shacl_py-{saved['version']}-py3-none-any.whl"
    ):
        raise SystemExit("Wheel does not match the reviewed pin")
    print(f"{wheel.name} sha256={digest}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--pin", action="store_true", help="Verify the exact version already selected"
    )
    parser.add_argument("--wheel", type=Path, help="Stage the locked wheel for CI")
    parser.add_argument(
        "--revision", help="Check a specific upstream SHA before publication"
    )
    args = parser.parse_args()
    saved = json.loads(LOCK.read_text(encoding="utf-8"))
    if args.wheel:
        stage(saved, args.wheel, args.revision)
        return
    current = Version(saved["version"])
    with urlopen("https://pypi.org/pypi/shacl-py/json", timeout=30) as reply:
        releases = json.load(reply)["releases"]
    version = current if args.pin else candidate(releases, current)
    if version is None:
        print("No compatible published version yet")
        return
    if str(version) not in releases:
        raise SystemExit(f"Waiting for shacl-py {version} on PyPI")
    if version == current and not saved.get("candidate") and not args.pin:
        return
    result = pin(version, releases[str(version)])
    if version == current and not saved.get("candidate") and result != saved:
        raise SystemExit("The published wheel or tag changed")

    LOCK.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
