"""Regression coverage for local path-only v5 bootstrap manifests."""
from __future__ import annotations

import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))
from configurable import compose  # noqa: E402
from schema import load_manifest, load_schema, expand_local_manifest  # noqa: E402


class LocalSplitManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = self.root / "workspace.yaml"
        self.config = self.root / "workspace-config.yaml"
        self.full = compose(load_manifest(PACKAGE / "workspace.example.yaml"), self.root, self.manifest.name)
        contract = copy.deepcopy(self.full)
        self.thin = {"extends": self.config.name, "bindings": [
            {"key": slot["key"], "path": slot.pop("binding")} for slot in contract["slots"]
        ]}
        self.contract = contract
        self.write()

    def write(self):
        self.manifest.write_text(yaml.safe_dump(self.thin), encoding="utf-8")
        self.config.write_text(yaml.safe_dump(self.contract), encoding="utf-8")

    def test_roundtrip(self):
        self.assertEqual(load_schema(self.manifest), self.full)

    def test_rejects_missing_duplicate_and_unknown_bindings(self):
        original = copy.deepcopy(self.thin)
        for bindings in (original["bindings"][:-1],
                         original["bindings"] + [original["bindings"][0]],
                         original["bindings"] + [{"key": "other.slot", "path": "other/"}]):
            self.thin["bindings"] = bindings
            self.write()
            with self.assertRaises(ValueError):
                load_schema(self.manifest)

    def test_rejects_escaping_and_recursive_extends(self):
        for path in ("../workspace-config.yaml", "/workspace-config.yaml", "workspace.yaml"):
            self.thin["extends"] = path
            self.write()
            with self.assertRaises(ValueError):
                load_schema(self.manifest)
        self.thin["extends"] = self.config.name
        self.contract["extends"] = self.config.name
        self.write()
        with self.assertRaises(ValueError):
            load_schema(self.manifest)

    def test_rejects_path_in_contract(self):
        self.contract["slots"][0]["binding"] = "elsewhere/"
        self.write()
        with self.assertRaises(ValueError):
            load_schema(self.manifest)

    def test_generate_and_helper_reject_policy_or_binding_drift(self):
        result = subprocess.run([sys.executable, str(PACKAGE / "generate.py"), "--target", str(self.root)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        helper = self.root / "tools" / "paths.py"

        def run_helper():
            return subprocess.run([sys.executable, str(helper), "wiki"], capture_output=True, text=True)

        self.assertEqual(run_helper().returncode, 0)
        self.contract["slots"][0]["description"] += " Changed."
        self.write()
        self.assertNotEqual(run_helper().returncode, 0)
        self.contract["slots"][0]["description"] = self.full["slots"][0]["description"]
        self.write()
        self.assertEqual(run_helper().returncode, 0)
        next(entry for entry in self.thin["bindings"] if entry["key"] == "wiki")["path"] = "elsewhere/"
        self.write()
        self.assertNotEqual(run_helper().returncode, 0)

    def test_policy_change_affects_expanded_manifest(self):
        before = expand_local_manifest(self.manifest, load_manifest(self.manifest))
        self.contract["slots"][0]["description"] += " Changed."
        self.write()
        after = expand_local_manifest(self.manifest, load_manifest(self.manifest))
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
