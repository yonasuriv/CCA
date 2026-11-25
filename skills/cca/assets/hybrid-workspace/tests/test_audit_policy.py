#!/usr/bin/env python3
# Schema v5 audit policy: an owner may declare severity for content-governance
# findings in workspace.yaml. Manifest integrity stays enforced, suppressed
# findings stay visible as warnings, and frozen profiles cannot be relaxed.
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import audit  # noqa: E402
from configurable import compose  # noqa: E402

BINDINGS = {
    "wiki": {"role": "knowledge.durable", "path": "wiki/"},
    "refs": {"role": "knowledge.reference", "path": "sources/"},
    "curated": {"role": "reference.curated", "path": "sources/curated/"},
    "collected": {"role": "reference.collected", "path": "sources/collected/"},
}


def manifest(**audit_block) -> dict:
    data = {"schema_version": 5, "cca": {"specification": "1.6.0"}, "bindings": dict(BINDINGS)}
    if audit_block:
        data["audit"] = audit_block.get("audit")
    return data


def workspace(audit_block: dict | None = None, *, loose: bool = False) -> Path:
    root = Path(tempfile.mkdtemp(prefix="cca-policy-"))
    data = manifest(audit=audit_block) if audit_block else manifest()
    (root / "workspace.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    collected = root / "sources" / "collected"
    collected.mkdir(parents=True)
    (collected / "note.md").write_text("# Captured\n\nNo provenance metadata.\n", encoding="utf-8")
    if loose:
        (root / "sources" / "loose.md").write_text("# Loose\n", encoding="utf-8")
    return root


def run_audit(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "audit.py"), "--target", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )


class PolicyTests(unittest.TestCase):
    def test_default_is_enforce(self) -> None:
        result = run_audit(workspace())
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[provenance]", result.stdout)

    def test_warn_downgrades_but_keeps_the_finding(self) -> None:
        result = run_audit(workspace({"checks": {"provenance": "warn"}}))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("WARN", result.stdout)
        self.assertIn("[provenance]", result.stdout)
        self.assertIn("(policy: warn)", result.stdout)

    def test_off_hides_the_failure_but_records_the_decision(self) -> None:
        result = run_audit(workspace({"checks": {"provenance": "off"}}))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("provenance=off", result.stdout)
        self.assertIn("not enforced by audit.checks.provenance=off", result.stdout)
        self.assertNotIn("FAIL (", result.stdout)

    def test_loose_sources_follow_the_reference_switch(self) -> None:
        strict = run_audit(workspace(loose=True))
        self.assertEqual(strict.returncode, 1, strict.stdout)
        self.assertIn("loose/unknown source entry", strict.stdout)
        partial = run_audit(workspace({"checks": {"provenance": "off"}}, loose=True))
        self.assertEqual(partial.returncode, 1, partial.stdout)
        self.assertIn("loose/unknown source entry", partial.stdout)
        relaxed = run_audit(workspace({"checks": {"reference": "off", "provenance": "off"}}, loose=True))
        self.assertEqual(relaxed.returncode, 0, relaxed.stdout)
        self.assertIn("not enforced by audit.checks.reference=off", relaxed.stdout)
        self.assertNotIn("loose/unknown source entry", relaxed.stdout)

    def test_manifest_integrity_cannot_be_switched_off(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bad = manifest(audit={"checks": {"cca-version": "off"}})
            with self.assertRaises(ValueError):
                compose(bad, Path(directory), "workspace.yaml")
            bad = manifest(audit={"checks": {"provenance": "ignore"}})
            with self.assertRaises(ValueError):
                compose(bad, Path(directory), "workspace.yaml")

    def test_unquoted_on_off_switches_are_accepted(self) -> None:
        # YAML 1.1 reads `off`/`on` as booleans; the manifest must not require quotes.
        root = Path(tempfile.mkdtemp(prefix="cca-policy-"))
        (root / "workspace.yaml").write_text(
            "schema_version: 5\n"
            "cca:\n  specification: '1.6.0'\n"
            "bindings:\n"
            "  wiki: {role: knowledge.durable, path: wiki/}\n"
            "  refs: {role: knowledge.reference, path: sources/}\n"
            "  curated: {role: reference.curated, path: sources/curated/}\n"
            "  collected: {role: reference.collected, path: sources/collected/}\n"
            "audit:\n  checks:\n    provenance: off\n",
            encoding="utf-8",
        )
        (root / "sources" / "collected").mkdir(parents=True)
        (root / "sources" / "collected" / "note.md").write_text("# Captured\n", encoding="utf-8")
        result = run_audit(root)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("provenance=off", result.stdout)

    def test_frozen_profiles_ignore_declared_policy(self) -> None:
        self.assertEqual(audit.audit_policy({"schema_version": 4, "audit": {"checks": {"provenance": "off"}}}), {})


if __name__ == "__main__":
    unittest.main()
