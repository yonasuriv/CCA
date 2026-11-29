# Configurable workspace (v5, opt-in)

Use lowercase workspace.yaml. The bundled workspace.schema.json validates the shape; configurable.py validates policy and references. Built-in roles inherit their security policy, but binding keys and paths are owner-defined. Unknown roles require explicit policy fields. The reference corpus is an optional capability with three dependent roles. Outputs declare a renderer and destination slot; deleting an output never deletes its old file.

For existing v3/v4 workspaces, run `python resolve.py --target <root> --migrate-v5` to print a candidate. Review it before replacing workspace.yaml. No filesystem content is moved. Run audit.py and generate.py --check against a copy first. Existing v2-v4 profiles remain unchanged. The frozen v3/v4 output label `host_index_adapter` is not a legal v5 key, so migration renames the key to `host.index.adapter` and keeps the `host_index_adapter` renderer and its destination. Regeneration rewrites the older profile's generated `CONTEXT.md` and `SPEC.md`; a hand-authored file at a generated destination is still refused. See workspace.example.yaml for a minimal example.

The migrated manifest is self-contained: it carries the complete slot policy, invariants, reference contract, and generation contract, so the repository states its own rules whether or not the skill is installed. A minimal manifest (`bindings` plus `role`/`path`) is still accepted as an authoring convenience and is expanded from the bundled contract on load; persisting the composed document, which `--migrate-v5` prints, makes a workspace self-contained. Self-contained integrity means internal consistency: the owner's manifest is authoritative for its own policy, while agents still must not edit it.

This is an experimental profile pending regression and migration review. It does not automatically rewrite external references or remove obsolete artifacts.

## Local split manifest

A self-contained v5 workspace may keep policy in one local YAML file and concrete paths in its root bootstrap:

```yaml
extends: _system/schemas/workspace-config.yaml
bindings:
- key: workspace.schema
  path: workspace.yaml
- key: lifecycle.archive
  path: 90-archive/
```

Include one key/path record for every slot in the contract. The referenced file contains the full v5 contract except each slot's binding; keys, IDs, roles, identity, audit and policy remain there. Keep the contract in a human-owned non-writable binding if it is inside a declared binding. The include is local, nonrecursive and cannot escape through a symlink. Existing full and bundled-profile manifests are unchanged. Generated helpers fingerprint the composed manifest, including both files, and fail closed on semantic drift. The root file remains the sole bootstrap.

## Audit policy

A `schema_version: 5` manifest may declare how much content governance the workspace enforces. The policy lives in the owner's manifest, so a repository stays self-describing and does not need the skill to be present to carry its own rules:

```yaml
audit:
  checks:
    provenance: warn   # enforce (default) | warn | off
    reference: off
    archive: enforce
```

Only `provenance`, `reference`, and `archive` findings are owner-tunable. Manifest integrity — schema shape, keys, policy matrix, bindings, and generation — is always enforced and cannot be switched off. `warn` reports the finding without failing the audit. `off` removes it from the failure set and prints one `[policy]` warning per relaxed category, so a relaxed workspace states what it does not enforce instead of hiding it.

With `provenance` relaxed, collected evidence may exist without `.source.yaml` sidecars or frontmatter provenance. That is a deliberate reduction of the reference contract's evidence guarantees for this workspace; the durable/reference semantic roles do not change. Frozen v2-v4 profiles ignore this block and keep their contract unchanged.

## Version policy

`cca.specification` is descriptive metadata, not a pin: it records the contract the owner wrote against. `cca.version_check` decides what the tools require.

```yaml
cca:
  specification: "1.6.2"   # optional; stable SemVer, informational
  version_check: on        # off | on (default) | strict
```

| `version_check` | Behavior |
|---|---|
| `off` | Skip the declared-version comparison entirely. |
| `on` | The installed CCA must be at least `cca.specification`; older manifests are accepted. No `specification` means no declared comparison. |
| `strict` | The installed CCA must equal `cca.specification` exactly. Requires `specification`. |

Unquoted `on`/`off` are accepted, because YAML 1.1 reads them as booleans. `--migrate-v5` writes the installed skill version, never a hardcoded literal, and defaults `version_check` to `on`. Regardless of policy, a configurable profile still needs an installed CCA that can read v5.
