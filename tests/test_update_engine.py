"""The index stable version alone cannot identify the newest beta."""

import unittest
from unittest.mock import patch

from packaging.version import Version

from scripts import update_engine


class UpdateTests(unittest.TestCase):
    def test_selects_beta_then_stable_and_ignores_yanks(self):
        def files(yanked=False):
            return [{"filename": "test-py3-none-any.whl", "yanked": yanked}]

        releases = {
            "0.4.0": files(),
            "0.4.1b16": files(),
            "0.4.1b17": files(),
            "0.4.1b18": files(True),
            "0.4.2b1": files(),
        }
        self.assertEqual(
            update_engine.candidate(releases, Version("0.4.1b16")), Version("0.4.1b17")
        )
        releases["0.4.1"] = files()
        for current in ("0.4.1b17", "0.4.1"):
            self.assertEqual(
                update_engine.candidate(releases, Version(current)), Version("0.4.1")
            )

    def test_unverified_wheel_is_rejected(self):
        files = [
            {
                "filename": "shacl_py-0.4.1b16-py3-none-any.whl",
                "yanked": False,
                "digests": {"sha256": "a" * 64},
            }
        ]
        with (
            patch.object(update_engine, "gh", side_effect=["1" * 40, "unrelated"]),
            self.assertRaisesRegex(SystemExit, "differs"),
        ):
            update_engine.pin(Version("0.4.1b16"), files)
