"""Check source selection and first-run failures for the desktop reader."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import build_reader


class BuildReaderTests(unittest.TestCase):
    def test_wrong_wheel_fails_before_install(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ):
            os.environ.pop("DS_VIEW_CANDIDATE_WHEEL", None)
            root = Path(work)
            lock = root / "lock.json"
            lock.write_text(
                json.dumps(
                    {"version": "0.4.1b16", "sha256": "0" * 64, "revision": "a" * 40}
                )
            )
            (root / "shacl_py-0.4.1b16-py3-none-any.whl").write_bytes(b"invalid")
            with (
                patch.object(build_reader, "LOCK", lock),
                self.assertRaisesRegex(SystemExit, "SHA256 mismatch"),
            ):
                build_reader.wheel_info(root)

    def test_installed_mode_rejects_an_older_reader_without_running_pip(self):
        with (
            patch.object(subprocess, "check_output", return_value="wrong"),
            patch.object(subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(SystemExit, "Rerun without --installed"):
                build_reader.reader_python(
                    Path("."),
                    Path("."),
                    {"shacl_py": "1", "sha256": "2" * 64},
                    installed_only=True,
                )
            run.assert_not_called()

    def test_missing_rust_stops_before_installing_dependencies(self):
        source = Path(__file__).resolve().parents[1] / "scripts/build_reader.py"
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            scripts = root / "scripts"
            scripts.mkdir()
            script = shutil.copy2(source, scripts)
            pip_log = root / "pip.log"
            result = subprocess.run(
                [sys.executable, str(script)],
                check=False,
                cwd=root,
                env={
                    **os.environ,
                    "PATH": str(root),
                    "PIP_LOG": str(pip_log),
                    "PIP_NO_INDEX": "1",
                },
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("rustc", result.stderr)
            self.assertIn("https://rustup.rs", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(pip_log.exists())
            self.assertFalse((root / ".reader-build").exists())
