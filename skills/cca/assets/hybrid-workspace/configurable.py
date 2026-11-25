"""Configurable profile: validate shape and compose owner-defined bindings."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

PACKAGE = Path(__file__).resolve().parent
CCA_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
CCA_VERSION_CHECKS = ("off", "on", "strict")

# v3/v4 output names are frozen contract labels; v5 output names are owner-defined
# keys that must match the configurable key grammar. Labels that are not legal
# keys are renamed on migration while their renderer keeps the frozen label.
OUTPUT_KEY_ALIASES = {"host_index_adapter": "host.index.adapter"}

AUDIT_LEVELS = ("enforce", "warn", "off")
AUDIT_TOGGLEABLE_CHECKS = ("archive", "provenance", "reference")
CONFIGURABLE_SINCE = (1, 6, 0)


def normalize_audit_checks(block) -> dict[str, str]:
    """Normalize owner audit switches; YAML 1.1 reads unquoted on/off as booleans."""
    checks = block.get("checks") if isinstance(block, dict) else None
    if not isinstance(checks, dict):
        return {}
    normalized: dict[str, str] = {}
    for category, level in checks.items():
        if level is True:
            level = "enforce"
        elif level is False:
            level = "off"
        normalized[category] = level
    return normalized


def normalize_cca_block(block) -> dict[str, str]:
    """Normalize the optional `cca` block.

    `specification` is descriptive metadata, not a pin: it records which contract
    the owner wrote against. `version_check` decides what the tools require.
    YAML 1.1 reads unquoted on/off as booleans, so both spellings are accepted.
    """
    if block is None:
        return {}
    if not isinstance(block, dict):
        raise ValueError("cca must be a mapping")
    unknown = set(block) - {"specification", "version_check"}
    if unknown:
        raise ValueError(f"cca: unknown keys {sorted(unknown)}")
    normalized = dict(block)
    if "version_check" in normalized:
        level = normalized["version_check"]
        if level is True:
            level = "on"
        elif level is False:
            level = "off"
        if level not in CCA_VERSION_CHECKS:
            raise ValueError(f"cca.version_check must be one of {list(CCA_VERSION_CHECKS)}")
        normalized["version_check"] = level
    effective = normalized.get("version_check", "on")
    specification = normalized.get("specification")
    if specification is not None:
        if not isinstance(specification, str) or not CCA_SEMVER_RE.fullmatch(specification):
            raise ValueError("cca.specification must be a stable SemVer string x.y.z")
    elif effective == "strict":
        raise ValueError("cca.version_check: strict requires cca.specification")
    return normalized


def compose(raw, root, manifest_name):
    from schema import load_manifest, validate_binding_text, resolves_within

    validator = Draft202012Validator(json.loads((PACKAGE / "workspace.schema.json").read_text(encoding="utf-8")))
    errors = sorted(validator.iter_errors(raw), key=lambda e: str(list(e.absolute_path)))
    if errors:
        raise ValueError("; ".join(f"{'.'.join(map(str, e.absolute_path)) or 'manifest'}: {e.message}" for e in errors))
    if manifest_name != "workspace.yaml":
        raise ValueError("schema v5 requires lowercase workspace.yaml")
    base = load_manifest(PACKAGE / "contracts" / "hybrid-workspace-v4.yaml")
    data = copy.deepcopy(base)
    defaults = {s["key"]: s for s in base["slots"]}
    roles = {}
    slots = []
    seen = {manifest_name.casefold()}
    # The bootstrap is implicit; all other bindings are owner-selected.
    slots.append(dict(defaults["workspace.schema"], id=1, binding=manifest_name))
    for key, spec in raw["bindings"].items():
        role, path = spec["role"], spec["path"]
        if key == "workspace.schema" or role == "workspace.schema":
            raise ValueError("workspace.schema is an implicit reserved binding")
        if role in roles and role in defaults:
            raise ValueError(f"duplicate built-in role {role}")
        if key in defaults and key != role:
            raise ValueError(f"binding key {key} is reserved for role {key}")
        roles[role] = key
        err = validate_binding_text(path)
        if err or not resolves_within(root, path):
            raise ValueError(f"bindings.{key}.path: {err or 'escapes workspace'}")
        folded = path.rstrip("/").casefold()
        if folded in seen:
            raise ValueError(f"bindings.{key}.path: duplicate destination")
        seen.add(folded)
        policy = {k: v for k, v in spec.items() if k not in {"role", "path"}}
        if role in defaults:
            slot = dict(defaults[role])
            for field, value in policy.items():
                if field in {"description", "requirement"}:
                    slot[field] = value
                elif field == "agent_access" and ("write", "read-only", "none").index(value) >= ("write", "read-only", "none").index(slot[field]):
                    slot[field] = value
                elif value != slot[field]:
                    raise ValueError(f"bindings.{key}.{field}: cannot change built-in role policy")
        else:
            required = {"category", "arity", "mutability", "indexed", "authority", "agent_access", "link_target", "requirement", "description"}
            if required - policy.keys():
                raise ValueError(f"bindings.{key}: custom role needs {sorted(required - policy.keys())}")
            slot = policy
        slot.update(key=key, binding=path, id=len(slots)+1, role=role)
        if (slot["arity"] == "dir") != path.endswith("/"):
            raise ValueError(f"bindings.{key}.path: arity does not match trailing slash")
        if slot["authority"] == "human" and slot["agent_access"] == "write" or slot["mutability"] == "immutable" and slot["agent_access"] == "write":
            raise ValueError(f"bindings.{key}: prohibited write policy")
        if slot["authority"] == "derived" and slot["mutability"] != "regenerate":
            raise ValueError(f"bindings.{key}: derived authority requires regenerate")
        if slot["link_target"] == "referenceable" and slot["mutability"] not in {"immutable", "append"}:
            raise ValueError(f"bindings.{key}: referenceable content must be preserved")
        if slot["category"] in {"state", "system", "asset"} and slot["link_target"] in {"graph", "referenceable"}:
            raise ValueError(f"bindings.{key}: operational content cannot enter durable graph")
        slots.append(slot)
    by_role = {s.get("role", s["key"]): s for s in slots}
    refs = {"knowledge.reference", "reference.curated", "reference.collected"}
    if refs & by_role.keys() and not refs <= by_role.keys():
        raise ValueError("reference capability requires knowledge.reference, reference.curated and reference.collected together")
    for role in ("reference.curated", "reference.collected"):
        if role in by_role:
            parent = Path(by_role["knowledge.reference"]["binding"])
            if Path(by_role[role]["binding"]).parent != parent:
                raise ValueError(f"{role} must be a direct child of knowledge.reference")
    for child in slots:
        for parent in slots:
            if child is parent:
                continue
            a, b = Path(child["binding"].casefold()), Path(parent["binding"].casefold())
            if b in a.parents and (parent["arity"] == "file" or (parent["mutability"] in {"immutable", "append"} and child.get("role") not in {"reference.curated", "reference.collected"})):
                raise ValueError(f"binding {child['key']} cannot nest beneath protected {parent['key']}")
    cca = normalize_cca_block(raw.get("cca"))
    data.update(schema_version=5, status="configurable", cca=cca, slots=slots)
    if "audit" in raw:
        data["audit"] = {"checks": normalize_audit_checks(raw["audit"])}
    if "identity" in raw:
        data["identity"] = raw["identity"]
    data["classification_roles"] = {s["key"]: base["classification_roles"].get(s.get("role"), s.get("role", s["key"])) for s in slots}
    data["privileged_operations"] = {roles[k]: v for k, v in base["privileged_operations"].items() if k in roles}
    data["boundary_trust"] = {roles[k]: v for k, v in base["boundary_trust"].items() if k in roles}
    data["evolution_contract"]["key_add_remove_or_rename"] = "workspace-local"
    outputs = raw.get("generation", {}).get("outputs", {})
    by_key = {s["key"]: s for s in slots}
    destinations = set()
    for name, spec in outputs.items():
        owner = by_key.get(spec["slot"])
        if not owner or owner["category"] not in {"system", "control"} or owner["authority"] not in {"derived", "shared"} or owner["agent_access"] != "write":
            raise ValueError(f"generation.outputs.{name}: requires writable derived/shared tooling binding")
        file = spec.get("file")
        if owner["arity"] == "dir":
            if not file or validate_binding_text(file) or "/" in file:
                raise ValueError(f"generation.outputs.{name}: requires a safe filename")
            dest = owner["binding"] + file
        else:
            if file is not None or owner["mutability"] != "regenerate":
                raise ValueError(f"generation.outputs.{name}: requires generated file binding")
            dest = owner["binding"]
        if not resolves_within(root, dest) or (root / dest).is_symlink():
            raise ValueError(f"generation.outputs.{name}: unsafe destination")
        if dest.casefold() in destinations or any(s is not owner and (dest.casefold() == s["binding"].rstrip("/").casefold() or s["arity"] == "dir" and Path(s["binding"].casefold()) in Path(dest.casefold()).parents and Path(owner["binding"].casefold()) in Path(s["binding"].casefold()).parents) for s in slots):
            raise ValueError(f"generation.outputs.{name}: destination collision")
        if spec["renderer"] in {"paths", "mkdirs"} and Path(dest).suffix.lower() not in {".py", ".sh"}:
            raise ValueError(f"generation.outputs.{name}: helper must end in .py or .sh")
        destinations.add(dest.casefold())
    data["generation_contract"] = {"outputs": outputs, "human_authored": ["workspace.schema"] + [s["key"] for s in slots if s.get("role") == "agent.instructions"], "index_policy": {k: v.get("indexed", "disabled") for k,v in outputs.items()}}
    aliases = raw.get("provenance_aliases", {})
    prov = data["reference_contract"]["provenance"]
    if set(aliases) - set(prov["required_fields"]):
        raise ValueError("unknown provenance alias")
    prov["representations"]["markdown_frontmatter"]["field_aliases"] = aliases
    return data


def _installed_cca_block() -> dict[str, str]:
    """Describe the contract this manifest was written against.

    The version comes from the installed skill; it is not a hardcoded literal,
    and readers compare it according to cca.version_check.
    """
    from schema import installed_cca_version

    try:
        version = installed_cca_version()
    except (OSError, ValueError):
        return {"version_check": "off"}
    return {"specification": version, "version_check": "on"}


def migrate(data):
    """Convert legacy effective data without moving any content."""
    bindings = {}
    for slot in data["slots"]:
        key = slot["key"]
        if key == "workspace.schema":
            continue
        bindings[key] = {"role": key, "path": slot["binding"], **{k: v for k,v in slot.items() if k not in {"id","key","binding"}}}
    outputs = {}
    for name, spec in data["generation_contract"]["outputs"].items():
        key = OUTPUT_KEY_ALIASES.get(name, name)
        if key in outputs:
            raise ValueError(f"migrated output key {key!r} is declared twice")
        outputs[key] = dict(spec, renderer="context" if name == "context.router" else name)
    result = {"schema_version": 5, "cca": _installed_cca_block(), "bindings": bindings, "generation": {"outputs": outputs}}
    if "identity" in data:
        result["identity"] = data["identity"]
    aliases = data["reference_contract"]["provenance"]["representations"]["markdown_frontmatter"].get("field_aliases")
    if aliases:
        result["provenance_aliases"] = aliases
    return result


FULL_V5_REQUIRED = (
    "schema_version", "status", "cca", "slots", "policy_definitions", "invariants",
    "reference_contract", "generation_contract", "classification_roles",
    "boundary_trust", "evolution_contract", "privileged_operations",
)
SLOT_POLICY_FIELDS = (
    "category", "arity", "mutability", "indexed", "authority",
    "agent_access", "link_target", "requirement", "description",
)
GENERATION_RENDERERS = {"paths", "mkdirs", "context", "spec", "host_index_adapter"}


def validate_full(doc, root, manifest_name):
    """Validate a self-contained v5 manifest without consulting the bundled contract.

    The owner's manifest is the authority for its own rules; this checks internal
    consistency only, so the repository keeps meaning if the skill is absent.
    """
    from schema import resolves_within, validate_binding_text

    if doc.get("schema_version") != 5 or isinstance(doc.get("schema_version"), bool):
        raise ValueError("a self-contained manifest must declare schema_version 5")
    if doc.get("status") != "configurable":
        raise ValueError("a self-contained v5 manifest must declare status: configurable")
    missing = [key for key in FULL_V5_REQUIRED if key not in doc]
    if missing:
        raise ValueError(
            f"self-contained v5 manifest is missing {missing}; "
            "run resolve.py --migrate-v5 to emit the complete manifest"
        )

    slots = doc["slots"]
    if not isinstance(slots, list) or not slots:
        raise ValueError("slots must be a non-empty list")
    keys: set[str] = set()
    destinations: set[str] = set()
    entries: list[tuple[str, str, dict]] = []
    for slot in slots:
        if not isinstance(slot, dict):
            raise ValueError("every slot must be a mapping")
        key = slot.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError("every slot must declare a string key")
        if key in keys:
            raise ValueError(f"duplicate slot key {key}")
        keys.add(key)
        absent = [field for field in SLOT_POLICY_FIELDS if field not in slot]
        if absent:
            raise ValueError(f"slot {key}: missing policy fields {absent}")
        binding = slot.get("binding")
        error = validate_binding_text(binding)
        if error or not resolves_within(root, binding):
            raise ValueError(f"slot {key}: invalid or escaping binding: {error or binding!r}")
        if (slot["arity"] == "dir") != binding.endswith("/"):
            raise ValueError(f"slot {key}: arity does not match trailing slash")
        folded = binding.rstrip("/").casefold()
        if folded in destinations:
            raise ValueError(f"slot {key}: duplicate destination {binding}")
        destinations.add(folded)
        if key == "workspace.schema" and binding != manifest_name:
            raise ValueError(f"slot workspace.schema must bind {manifest_name}")
        if slot["authority"] == "human" and slot["agent_access"] == "write" or slot["mutability"] == "immutable" and slot["agent_access"] == "write":
            raise ValueError(f"slot {key}: prohibited write policy")
        if slot["authority"] == "derived" and slot["mutability"] != "regenerate":
            raise ValueError(f"slot {key}: derived authority requires regenerate")
        if slot["link_target"] == "referenceable" and slot["mutability"] not in {"immutable", "append"}:
            raise ValueError(f"slot {key}: referenceable content must be preserved")
        if slot["category"] in {"state", "system", "asset"} and slot["link_target"] in {"graph", "referenceable"}:
            raise ValueError(f"slot {key}: operational content cannot enter durable graph")
        entries.append((key, slot.get("role", key), slot))

    by_role = {role: slot for _, role, slot in entries}
    references = {"knowledge.reference", "reference.curated", "reference.collected"}
    if references & by_role.keys() and not references <= by_role.keys():
        raise ValueError("reference capability requires knowledge.reference, reference.curated and reference.collected together")
    for role in ("reference.curated", "reference.collected"):
        if role in by_role:
            parent = Path(by_role["knowledge.reference"]["binding"])
            if Path(by_role[role]["binding"]).parent != parent:
                raise ValueError(f"{role} must be a direct child of knowledge.reference")
    for _, _, child in entries:
        for _, _, parent in entries:
            if child is parent:
                continue
            child_path, parent_path = Path(child["binding"].casefold()), Path(parent["binding"].casefold())
            protected = parent["arity"] == "file" or (
                parent["mutability"] in {"immutable", "append"}
                and child.get("role") not in {"reference.curated", "reference.collected"}
            )
            if parent_path in child_path.parents and protected:
                raise ValueError(f"binding {child['key']} cannot nest beneath protected {parent['key']}")

    contract = doc["generation_contract"]
    outputs = contract.get("outputs") if isinstance(contract, dict) else None
    if not isinstance(outputs, dict):
        raise ValueError("generation_contract.outputs must be a mapping")
    by_key = {key: slot for key, _, slot in entries}
    generated: set[str] = set()
    for name, spec in outputs.items():
        if not isinstance(spec, dict):
            raise ValueError(f"generation.outputs.{name} must be a mapping")
        if spec.get("renderer") not in GENERATION_RENDERERS:
            raise ValueError(f"generation.outputs.{name}: unknown renderer {spec.get('renderer')!r}")
        owner = by_key.get(spec.get("slot"))
        if not owner or owner["category"] not in {"system", "control"} or owner["authority"] not in {"derived", "shared"} or owner["agent_access"] != "write":
            raise ValueError(f"generation.outputs.{name}: requires writable derived/shared tooling binding")
        file = spec.get("file")
        if owner["arity"] == "dir":
            if not file or validate_binding_text(file) or "/" in file:
                raise ValueError(f"generation.outputs.{name}: requires a safe filename")
            destination = owner["binding"] + file
        else:
            if file is not None or owner["mutability"] != "regenerate":
                raise ValueError(f"generation.outputs.{name}: requires generated file binding")
            destination = owner["binding"]
        if not resolves_within(root, destination) or (root / destination).is_symlink():
            raise ValueError(f"generation.outputs.{name}: unsafe destination")
        own_binding = owner["binding"].rstrip("/").casefold()
        if destination.casefold() in generated or (
            destination.rstrip("/").casefold() in destinations and destination.rstrip("/").casefold() != own_binding
        ):
            raise ValueError(f"generation.outputs.{name}: destination collision")
        generated.add(destination.casefold())
        if spec["renderer"] in {"paths", "mkdirs"} and Path(destination).suffix.lower() not in {".py", ".sh"}:
            raise ValueError(f"generation.outputs.{name}: helper must end in .py or .sh")

    doc["cca"] = normalize_cca_block(doc.get("cca"))

    if "audit" in doc:
        block = doc["audit"]
        checks = normalize_audit_checks(block)
        if not isinstance(block, dict) or not isinstance(block.get("checks"), dict):
            raise ValueError("audit must declare a checks mapping")
        if set(checks) - set(AUDIT_TOGGLEABLE_CHECKS):
            raise ValueError(f"audit.checks may only toggle {sorted(AUDIT_TOGGLEABLE_CHECKS)}")
        if set(checks.values()) - set(AUDIT_LEVELS):
            raise ValueError(f"audit.checks levels must be {list(AUDIT_LEVELS)}")
        doc["audit"] = {"checks": checks}
    return doc
