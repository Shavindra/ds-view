"""Build the native Tauri sidecar from the pinned shacl-py wheel."""

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "reader/shacl-py.json"


def wheel_info(build):
    pin = json.loads(LOCK.read_text(encoding="utf-8"))
    version = pin["version"]
    filename = f"shacl_py-{version}-py3-none-any.whl"
    local = os.environ.get("DS_VIEW_CANDIDATE_WHEEL")
    if local:
        if os.environ.get("CI"):
            raise SystemExit("Local candidate wheels are disabled in CI")
        wheel = Path(local).resolve(strict=True)
        if wheel.name != filename:
            raise SystemExit(f"Expected {filename}")
        revision = "local-candidate"
    else:
        if not (
            re.fullmatch("[0-9a-f]{64}", pin.get("sha256", ""))
            and re.fullmatch("[0-9a-f]{40}", pin.get("revision", ""))
        ):
            raise SystemExit(
                "Missing published wheel lock. Run python scripts/update_engine.py --pin after the upstream release."
            )
        revision = pin["revision"]
        wheel = build / filename
        if pin.get("candidate") and os.environ.get("GITHUB_REF") == "refs/heads/main":
            raise SystemExit("Cannot release a candidate reader")
        if not wheel.exists() and pin.get("candidate"):
            raise SystemExit(
                "Build the preflight wheel with python scripts/update_engine.py --wheel .reader-build"
            )
        if not wheel.exists():
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "download",
                    "--no-deps",
                    "--only-binary=:all:",
                    "--index-url",
                    "https://pypi.org/simple",
                    "--dest",
                    str(build),
                    f"shacl-py=={version}",
                ],
                check=True,
            )
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if not local and digest != pin["sha256"]:
        raise SystemExit(f"SHA256 mismatch for {filename}")
    return wheel, {
        "ds_view": json.loads((ROOT / "package.json").read_text(encoding="utf-8"))[
            "version"
        ],
        "shacl_py": version,
        "revision": revision,
        "sha256": digest,
    }


def git_options():
    # Dugite verifies its platform archive against the hash in its locked manifest.
    package = ROOT / "node_modules/dugite"
    portable = package / "git"
    executable = portable / ("ucrt64/bin/git.exe" if os.name == "nt" else "bin/git")
    if not executable.is_file():
        downloader = package / "script/download-git.js"
        if not downloader.is_file():
            raise SystemExit(
                "Run 'npm ci' in the ds-view checkout before building the reader."
            )
        subprocess.run(["node", str(downloader)], check=True)

    options = ["--runtime-hook", str(ROOT / "reader/git_runtime.py")]
    if os.name == "nt":
        # The local Git commands used by MetaLad are built into git.exe. Keep its
        # four non-system DLLs alongside it without changing their signed bytes.
        for name in (
            "git.exe",
            "libiconv-2.dll",
            "libintl-8.dll",
            "libpcre2-8-0.dll",
            "zlib1.dll",
        ):
            options.extend(["--add-data", f"{executable.parent / name}:ds-git"])
        options.extend(
            [
                "--add-data",
                f"{portable / 'LICENSE.txt'}:ds-git",
                "--add-data",
                f"{portable / 'ucrt64/share/licenses'}:ds-git/licenses",
            ]
        )
    else:
        options.extend(["--add-binary", f"{executable}:ds-git"])
    return options


def desktop_assets(build):
    rules = []
    for package, family, weights in (
        ("ibm-plex-sans", "IBM Plex Sans", (400, 500, 600)),
        ("ibm-plex-mono", "IBM Plex Mono", (400,)),
        ("source-serif-4", "Source Serif 4", (500, 600)),
    ):
        fonts = ROOT / "node_modules/@fontsource" / package / "files"
        for weight in weights:
            data = (fonts / f"{package}-latin-{weight}-normal.woff2").read_bytes()
            encoded = base64.b64encode(data).decode("ascii")
            rules.append(
                f"@font-face {{font-family:'{family}';font-weight:{weight};"
                f"font-style:normal;src:url(data:font/woff2;base64,{encoded}) format('woff2');}}"
            )
    css = build / "desktop-fonts.css"
    css.write_text("\n".join(rules), encoding="ascii")
    return [
        arg
        for path in (
            css,
            ROOT / "reader/desktop_app.py",
            ROOT / "reader/desktop_controls.js",
        )
        for arg in ("--add-data", f"{path}:.")
    ]


def reader_python(build, wheel, info, *, installed_only):
    env = build / "venv"
    python = (
        Path(sys.executable)
        if installed_only
        else env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    pip = [str(python), "-I", "-m", "pip"]
    if not installed_only:
        subprocess.run(
            [sys.executable, "-I", "-m", "venv", "--clear", str(env)], check=True
        )
        subprocess.run(
            [
                *pip,
                "install",
                "--require-hashes",
                "-r",
                str(ROOT / "reader/requirements.txt"),
            ],
            check=True,
        )
        subprocess.run([*pip, "install", "--no-deps", f"{wheel}[research]"], check=True)
    installed = subprocess.check_output(
        [
            str(python),
            "-I",
            "-c",
            (
                "from importlib.metadata import distribution; import json; "
                "d=distribution('shacl-py'); print(d.version, json.loads(d.read_text('direct_url.json') or '{}').get('archive_info',{}).get('hashes',{}).get('sha256'))"
            ),
        ],
        text=True,
    ).strip()
    if installed != f"{info['shacl_py']} {info['sha256']}":
        raise SystemExit("Unexpected installed wheel. Rerun without --installed.")
    subprocess.run([*pip, "check"], check=True)
    return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--installed",
        action="store_true",
        help="Use this interpreter's dependencies if the installed wheel matches the lock",
    )
    parser.add_argument(
        "--target", help="Native host triple for sidecar-only builds without Rust"
    )
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 14):
        parser.error("Build with Python 3.14.")
    try:
        target = (
            args.target
            or subprocess.check_output(
                ["rustc", "--print", "host-tuple"], stderr=subprocess.PIPE, text=True
            ).strip()
        )
    except FileNotFoundError:
        parser.error(
            "The Rust compiler (rustc) is missing from PATH. Install stable Rust from "
            "https://rustup.rs or load your existing toolchain, then check 'rustc --version'."
        )
    except subprocess.CalledProcessError as error:
        parser.error(
            f"Could not determine the Rust host target. {error.stderr.strip()}"
        )
    build = ROOT / ".reader-build"
    build.mkdir(exist_ok=True)
    wheel, info = wheel_info(build)
    print(f"Building with {info}", flush=True)
    git_args = git_options()
    python = reader_python(build, wheel, info, installed_only=args.installed)
    stamp = build / "build-info.json"
    stamp.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    suffix = ".exe" if os.name == "nt" else ""
    cmd = [
        str(python),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--add-data",
        f"{stamp}:.",
        "--exclude-module",
        "playwright",
        "--collect-data",
        "rfc3987_syntax",
        "--onefile",
        "--name",
        "ds-reader",
        *git_args,
        *desktop_assets(build),
        "--distpath",
        str(build / "dist"),
        "--workpath",
        str(build / "work"),
        "--specpath",
        str(build),
        "--additional-hooks-dir",
        str(ROOT / "reader/hooks"),
        "--collect-data",
        "shacl_py",
        "--copy-metadata",
        "shacl-py",
        "--recursive-copy-metadata",
        "datalad-metalad",
        "--collect-data",
        "datalad",
        "--collect-data",
        "datalad_metalad",
        "--collect-data",
        "dataladmetadatamodel",
        "--copy-metadata",
        "datalad-deprecated",
        "--collect-data",
        "streamlit",
        "--collect-submodules",
        "streamlit",
        "--recursive-copy-metadata",
        "streamlit",
        "--hidden-import",
        "shacl_py.app",
        "--exclude-module",
        "pytest",
    ]
    cmd.append(str(ROOT / "reader/main.py"))
    subprocess.run(cmd, check=True)
    frozen = build / "dist" / f"ds-reader{suffix}"
    actual = json.loads(
        subprocess.check_output([str(frozen), "--build-info"], text=True)
    )
    if actual != info:
        raise SystemExit(f"The reader reports unexpected build information {actual!r}")
    dest = ROOT / "src-tauri/binaries" / f"ds-reader-{target}{suffix}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(frozen, dest)
    print(f"Bundled shacl-py {actual} in {dest}")


if __name__ == "__main__":
    main()
