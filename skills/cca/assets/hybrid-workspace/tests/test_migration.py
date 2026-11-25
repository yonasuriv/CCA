#!/usr/bin/env python3
# Schema v5 migration: a v3/v4 candidate must compose against the bundled
# configurable schema, preserve every binding, and keep every generated
# destination when a contract output label is renamed to a legal v5 key.
from __future__ import annotations

import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from configurable import compose, migrate  # noqa: E402
import configurable  # noqa: E402
import schema as schema_module  # noqa: E402
from schema import (  # noqa: E402
    compose_manifest,
    contract_fingerprint,
    generated_outputs,
    load_manifest,
    normalize_prose,
)

OUTPUT_KEY_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)*$")
TEMPLATE = load_manifest(ROOT / "WORKSPACE.yaml")
BINDINGS = {s["key"]: s["binding"] for s in TEMPLATE["slots"] if s["key"] != "workspace.schema"}
V4_ONLY = {"system.schemas": "_system/schemas/", "agent.rules": "_system/rules/"}


def manifest(version: int) -> dict:
    bindings = dict(BINDINGS)
    if version == 4:
        bindings.update(V4_ONLY)
    return {
        "extends": {
            "profile": "hybrid-workspace",
            "schema_version": version,
            "fingerprint": contract_fingerprint("hybrid-workspace", version),
        },
        "cca": {"specification": "1.5.0"},
        "bindings": bindings,
    }


def workspace(version: int) -> Path:
    root = Path(tempfile.mkdtemp(prefix="cca-migrate-"))
    (root / "workspace.yaml").write_text(yaml.safe_dump(manifest(version), sort_keys=False), encoding="utf-8")
    (root / "AGENTS.md").write_text((ROOT / "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8")
    return root


def run(tool: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(ROOT / tool), *args], text=True, capture_output=True, check=False)


class MigrationTests(unittest.TestCase):
    def migrate(self, version: int) -> tuple[dict, dict]:
        full = compose_manifest(manifest(version), "workspace.yaml")
        with tempfile.TemporaryDirectory() as directory:
            composed = compose(migrate(full), Path(directory), "workspace.yaml")
        return full, composed

    def test_candidate_composes_without_moving_anything(self) -> None:
        for version in (3, 4):
            with self.subTest(version=version):
                full, composed = self.migrate(version)
                self.assertEqual(composed["schema_version"], 5)
                self.assertEqual(
                    {s.get("role", s["key"]): s["binding"] for s in composed["slots"]},
                    {s["key"]: s["binding"] for s in full["slots"]},
                )
                self.assertEqual(
                    sorted(generated_outputs(composed).values()),
                    sorted(generated_outputs(full).values()),
                )

    def test_output_keys_are_legal_and_renderers_are_preserved(self) -> None:
        _, composed = self.migrate(4)
        outputs = composed["generation_contract"]["outputs"]
        for name in outputs:
            self.assertRegex(name, OUTPUT_KEY_RE)
        self.assertEqual(outputs["context.router"]["renderer"], "context")
        self.assertEqual(outputs["host.index.adapter"]["renderer"], "host_index_adapter")
        self.assertEqual(outputs["host.index.adapter"]["file"], "obsidian-excludes.txt")

    def test_cli_candidate_audits_and_regenerates(self) -> None:
        root = workspace(4)
        seeded = run("generate.py", "--target", str(root))
        self.assertEqual(seeded.returncode, 0, seeded.stdout + seeded.stderr)
        migrated = run("resolve.py", "--target", str(root), "--migrate-v5")
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        (root / "workspace.yaml").write_text(migrated.stdout, encoding="utf-8")
        # The v4 artifacts now carry older headers: regeneration must adopt them.
        generated = run("generate.py", "--target", str(root))
        self.assertEqual(generated.returncode, 0, generated.stdout + generated.stderr)
        self.assertEqual(run("generate.py", "--target", str(root), "--check").returncode, 0)
        audited = run("audit.py", "--target", str(root))
        self.assertEqual(audited.returncode, 0, audited.stdout + audited.stderr)

    def test_full_manifest_is_authoritative_without_the_bundled_contract(self) -> None:
        _, composed = self.migrate(4)
        root = Path(tempfile.mkdtemp(prefix="cca-full-"))
        (root / "workspace.yaml").write_text(yaml.safe_dump(composed, sort_keys=False), encoding="utf-8")
        original = configurable.compose

        def forbidden(*_args, **_kwargs):
            raise AssertionError("a self-contained manifest must not consult the bundled contract")

        configurable.compose = forbidden
        try:
            loaded = schema_module.load_schema(root / "workspace.yaml")
        finally:
            configurable.compose = original
        self.assertEqual(normalize_prose(loaded), normalize_prose(composed))

    def test_hand_authored_document_at_a_generated_destination_is_protected(self) -> None:
        root = workspace(4)
        seeded = run("generate.py", "--target", str(root))
        self.assertEqual(seeded.returncode, 0, seeded.stdout + seeded.stderr)
        migrated = run("resolve.py", "--target", str(root), "--migrate-v5")
        (root / "workspace.yaml").write_text(migrated.stdout, encoding="utf-8")
        (root / "CONTEXT.md").write_text("# Context router\n\nMy own notes.\n", encoding="utf-8")
        refused = run("generate.py", "--target", str(root))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("refusing to overwrite CONTEXT.md", refused.stderr)


if __name__ == "__main__":
    unittest.main()
