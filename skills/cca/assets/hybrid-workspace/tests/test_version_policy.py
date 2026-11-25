#!/usr/bin/env python3
# Schema v5 version policy: `cca.specification` records the contract the owner
# wrote against, `cca.version_check` decides whether the tools enforce it, and
# migration records the installed skill version instead of a hardcoded pin.
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from configurable import compose, migrate, normalize_cca_block  # noqa: E402
from schema import installed_cca_version, load_schema  # noqa: E402

INSTALLED = installed_cca_version()
BINDINGS = {"wiki": {"role": "knowledge.durable", "path": "wiki/"}}


def manifest(declared: str | None = None, check: str | bool | None = None) -> dict:
    block: dict[str, object] = {}
    if declared is not None:
        block["specification"] = declared
    if check is not None:
        block["version_check"] = check
    return {"schema_version": 5, "cca": block, "bindings": dict(BINDINGS)}


def workspace(declared: str | None = None, check: str | bool | None = None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="cca-version-"))
    (root / "workspace.yaml").write_text(
        yaml.safe_dump(manifest(declared, check), sort_keys=False), encoding="utf-8"
    )
    return root


def run_audit(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "audit.py"), "--target", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )


class VersionPolicyTests(unittest.TestCase):
    def test_off_does_not_compare_the_declared_version(self) -> None:
        result = run_audit(workspace("99.0.0", "off"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("version_check=off", result.stdout)
        self.assertNotIn("[cca-version]", result.stdout)

    def test_on_rejects_a_contract_newer_than_the_installed_skill(self) -> None:
        result = run_audit(workspace("99.0.0", "on"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[cca-version]", result.stdout)
        self.assertIn("installed CCA is older", result.stdout)

    def test_on_accepts_a_declared_version_at_or_below_the_installed_skill(self) -> None:
        result = run_audit(workspace(INSTALLED, "on"))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_strict_requires_an_exact_match(self) -> None:
        exact = run_audit(workspace(INSTALLED, "strict"))
        self.assertEqual(exact.returncode, 0, exact.stdout)
        older = run_audit(workspace("1.0.0", "strict"))
        self.assertEqual(older.returncode, 1, older.stdout)
        self.assertIn("version_check=strict requires CCA 1.0.0", older.stdout)

    def test_version_check_defaults_to_on(self) -> None:
        # Declared metadata without a switch is still compared; the switch is opt-out.
        result = run_audit(workspace("99.0.0"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("installed CCA is older", result.stdout)

    def test_migration_records_the_installed_version_not_a_pin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            composed = compose(
                migrate(
                    {
                        "slots": [],
                        "generation_contract": {"outputs": {}},
                        "reference_contract": {"provenance": {"representations": {"markdown_frontmatter": {}}}},
                    }
                ),
                Path(directory),
                "workspace.yaml",
            )
        self.assertEqual(composed["cca"]["specification"], INSTALLED)
        self.assertEqual(composed["cca"]["version_check"], "on")

    def test_cca_block_rejects_invalid_shapes(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown keys"):
            normalize_cca_block({"specification": INSTALLED, "pin": True})
        with self.assertRaisesRegex(ValueError, "stable SemVer"):
            normalize_cca_block({"specification": "latest"})
        with self.assertRaisesRegex(ValueError, "version_check must be one of"):
            normalize_cca_block({"version_check": "sometimes"})
        with self.assertRaisesRegex(ValueError, "strict requires cca.specification"):
            normalize_cca_block({"version_check": "strict"})

    def test_unquoted_on_off_are_accepted(self) -> None:
        self.assertEqual(normalize_cca_block({"version_check": False}), {"version_check": "off"})
        self.assertEqual(normalize_cca_block({"version_check": True}), {"version_check": "on"})

    def test_self_contained_manifest_validates_its_cca_block(self) -> None:
        root = workspace(INSTALLED, "on")
        loaded = load_schema(root / "workspace.yaml")
        (root / "workspace.yaml").write_text(yaml.safe_dump(loaded, sort_keys=False), encoding="utf-8")
        self.assertEqual(load_schema(root / "workspace.yaml")["cca"]["version_check"], "on")
        data = yaml.safe_load((root / "workspace.yaml").read_text(encoding="utf-8"))
        data["cca"] = {"specification": "not-a-version"}
        (root / "workspace.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "stable SemVer"):
            load_schema(root / "workspace.yaml")


if __name__ == "__main__":
    unittest.main()
