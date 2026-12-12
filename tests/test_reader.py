"""Exercise the bundled reader against a live DataLad store and a YAML catalogue."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from queue import Queue
from threading import Thread
from unittest.mock import patch

from datalad.api import create, meta_add
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/catalogue"


def installed_environment():
    # Keep Windows system utilities for WebView2, but hide developer toolchains.
    system = (
        str(Path(os.environ["SystemRoot"]) / "System32")
        if os.name == "nt"
        else "/nonexistent"
    )
    return {**os.environ, "PATH": system}


@contextmanager
def viewer(binary, root, *, invalid=False):
    with subprocess.Popen(
        [binary, "--view", str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=installed_environment(),
    ) as process:
        try:
            output = Queue()
            Thread(
                target=lambda: output.put(process.stdout.readline()), daemon=True
            ).start()
            info = json.loads(output.get(timeout=60))
            if invalid:
                assert "error" in info, info
                yield info["error"]
                return
            assert "url" in info, info
            with sync_playwright() as pw:
                engine = getattr(pw, os.environ.get("DS_VIEW_ENGINE", "chromium"))
                browser = engine.launch(
                    executable_path=os.environ.get("DS_CHROMIUM_PATH")
                )
                try:
                    page = browser.new_page()
                    page.goto(
                        info["url"] + "?embed=true", wait_until="domcontentloaded"
                    )
                    expect(page.locator(".study header")).to_be_visible(timeout=45000)
                    yield page
                finally:
                    browser.close()
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=25)
            except subprocess.TimeoutExpired:
                process.kill()
                raise


def check_store(binary, workspace):
    config = workspace / "gitconfig"
    config.write_text(
        "[user]\nname = DS View test\nemail = test@example.org\n", encoding="utf-8"
    )
    with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
        root = workspace / "data set å"
        dataset = create(path=str(root), annex=False, result_renderer="disabled")
        filename = "measurements.tsv"
        (root / filename).write_text("value\n5\n", encoding="utf-8")
        dataset.save(result_renderer="disabled")
        record = {
            "type": "dataset",
            "dataset_id": dataset.id,
            "dataset_version": dataset.repo.get_hexsha(),
            "extractor_name": "example",
            "extractor_version": "1",
            "extraction_parameter": {},
            "extraction_time": 1700000000.0,
            "agent_name": "DS View test",
            "agent_email": "test@example.org",
            "extracted_metadata": {"@type": "Dataset", "name": "Stored observations"},
        }
        meta_add(record, dataset=dataset, result_renderer="disabled")
        meta_add(
            {
                **record,
                "type": "file",
                "path": filename,
                "extracted_metadata": {"unit": "metre"},
            },
            dataset=dataset,
            result_renderer="disabled",
        )

        def fingerprint():
            return {
                p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).digest()
                for p in root.rglob("*")
                if p.is_file()
            }

        before = fingerprint()
        with viewer(binary, root) as page:
            expect(page.locator(".study")).to_contain_text("Stored observations")
            page.get_by_role("link", name=filename).click()
            page.get_by_role("link", name="Open page").click()
            expect(page.locator(".filepage pre").last).to_contain_text("metre")
            expect(page.locator(".filepage")).to_contain_text("value")
        assert fingerprint() == before, "Browsing modified the DataLad project"


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.binary = next((ROOT / "src-tauri/binaries").glob("ds-reader-*"))

    def test_real_metalad_store(self):
        with tempfile.TemporaryDirectory() as work:
            check_store(self.binary, Path(work))

    @unittest.skipIf(
        os.name == "nt", "Windows installations commonly use unlocked annex pointers"
    )
    def test_available_annex_link_and_external_symlink(self):
        with tempfile.TemporaryDirectory() as work:
            root = shutil.copytree(FIXTURE, Path(work) / "catalogue")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            path = root / "paper/raw/readings.csv"
            body = path.read_bytes()
            key = f"SHA256E-s{len(body)}--{hashlib.sha256(body).hexdigest()}.csv"
            obj = root / ".git/annex/objects/XX/YY" / key / key
            obj.parent.mkdir(parents=True)
            path.rename(obj)
            path.symlink_to(os.path.relpath(obj, path.parent))
            with viewer(self.binary, root) as page:
                page.locator(".study header").get_by_role("link", name="Papers").click()
                page.get_by_role("link", name=path.name).click()
                expect(page.locator(".drawer")).to_contain_text("Local")
                path.unlink()
                external = Path(work) / "unrelated.csv"
                external.write_bytes(b"SECRET,hidden\n8,9\n")
                path.symlink_to(external)
                page.reload(wait_until="domcontentloaded")
                expect(
                    page.locator(".study header, [data-testid=stAlert]").first
                ).to_be_visible(timeout=20000)
                expect(page.locator("body")).not_to_contain_text("SECRET")

    def test_unavailable_annex_pointer(self):
        with tempfile.TemporaryDirectory() as work:
            root = shutil.copytree(FIXTURE, Path(work) / "catalogue")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            path = root / "paper/raw/readings.csv"
            pointer = b"/annex/objects/SHA256E-s5--" + b"0" * 64 + b".csv\n"
            path.write_bytes(pointer)
            with viewer(self.binary, root) as page:
                page.locator(".study header").get_by_role("link", name="Papers").click()
                page.get_by_role("link", name=path.name).click()
                expect(page.locator(".drawer")).to_contain_text("Remote (annexed)")
            self.assertEqual(path.read_bytes(), pointer)

    def test_invalid_project_has_no_success_handshake(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / ".shacl-py").mkdir()
            (root / ".shacl-py/config.yaml").write_text("template: missing.yaml\n")
            with viewer(self.binary, root, invalid=True) as error:
                self.assertIn("missing.yaml", error)

    def test_typed_collections_and_attachments(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / ".shacl-py").mkdir()
            (root / ".shacl-py/config.yaml").write_text("""template: generic
catalogue_sync: {provider: deliberately-absent}
collections:
  tools: {data: records.yaml, schema: records.json, records: tools}
  guides: {data: records.yaml, schema: records.json, records: guides}
relationships:
  - {from: tools, field: guide, to: guides, label: Uses}
""")
            (root / "records.json").write_text('{"type":"object"}')
            (root / "records.yaml").write_text("""tools:
  - {id: 1, name: Compass, guide: 1, attachments: [manual.pdf]}
guides:
  - {id: 1, name: Field guide}
""")
            (root / "manual.pdf").write_bytes(b"%PDF-1.7\n")
            with (
                patch.dict(os.environ, {"SHACL_PY_AUTO_SYNC": "1"}),
                viewer(self.binary, root) as page,
            ):
                expect(page.get_by_role("button", name="Open PDF")).to_be_visible()
                expect(page.locator("body")).not_to_contain_text("Catalogue sync")
                page.locator(".record-links a").click()
                expect(page.get_by_role("heading", name="Field guide")).to_be_visible()
                page.get_by_role("link", name="Graph", exact=True).click()
                expect(page.locator("a.node")).to_have_count(2, timeout=45000)

    def test_dataset_page_preserves_distinct_ids(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:p'}
  datasets:
    - {pid: 'urn:a', title: Raw, source_url: 'https://example.org/shared'}
    - {pid: 'urn:b', title: Derived, source_url: 'https://example.org/shared', source_datasets: ['urn:a']}
""")
            with viewer(self.binary, root) as page:
                expect(page.locator("aside .record-title")).to_have_text(
                    ["Raw", "Derived"]
                )


if __name__ == "__main__":
    unittest.main()
