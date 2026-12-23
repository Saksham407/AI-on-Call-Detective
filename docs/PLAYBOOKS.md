# Playbooks

Playbooks are generic, versioned investigation guides for the incident agent. They are
stored as one YAML file per failure class under `agent/playbooks/` and validated with
Pydantic (`agent/playbooks.py`).

## Included classes

| File | Failure class |
|---|---|
| `data_pipeline.yaml` | Data pipeline execution, scheduling, or input starvation |
| `schema_data_contract.yaml` | Schema, type, nullability, or data contract drift |
| `sql_transformation.yaml` | SQL or transformation logic and resource errors |
| `gcp_degradation_misconfiguration.yaml` | Managed cloud service degradation or misconfiguration |
| `auth_permissions_connectivity.yaml` | Authentication, permissions, or connectivity |
| `infrastructure_config_change.yaml` | Infrastructure, deployment, or configuration change |
| `api_rate_limit_dependency.yaml` | External API, rate limit, or dependency failure |
| `data_quality_source_data.yaml` | Data quality, source data, or reconciliation failure |
| `framework_application_code.yaml` | Framework or application code failure |
| `generic_fallback.yaml` | Fallback when triage is unsure |

## Schema

Every file is validated by the `Playbook` Pydantic model with unexpected fields forbidden.
Each file contains:

- `version` (integer, bumped for breaking edits), `id` (must match the filename stem),
  `title`, `failure_domain`, `description`
- `symptom_features`: generic symptom phrases used by triage and fallback matching
- `competing_hypotheses`: at least two hypotheses, each with `id`, `statement`,
  `failure_domain`, `component_hint`, `mechanism`, `trigger_hint`, `prior`,
  `confirming_test`, and `disproving_test`
- `evidence_to_collect`: ordered steps by `connector`, with purpose, argument hints,
  expected observations, and which hypotheses they discriminate
- `look_alike_causes`
- `symptom_vs_cause`: how to separate the reported symptom from the underlying cause
- `severity_hints`
- `missing_to_report`

Playbooks contain no scenario names, product-specific error strings, table names, or
expected answers.

## Triage selection

1. The triage model sees a compact catalog (`id`, `title`, `failure_domain`,
   `symptom_features`) and may return up to two `playbook_ids`.
2. Code validates the ids, caps the selection at two, and uses `generic_fallback.yaml`
   when no requested id is valid or when feature matching is uncertain.
3. Only the selected playbooks are loaded into the `HYPOTHESISE`, `PLAN_TESTS`,
   `EVALUATE`, and `DIAGNOSE` contexts. This keeps per-run token use bounded.
4. Playbooks guide the agent but never restrict which connectors it may use. Past
   incidents are hints, not proof.

## Adding a failure class

Adding a class requires adding one YAML file to `agent/playbooks/`; no code change is
needed. The filename stem must equal the YAML `id`, and the file must pass Pydantic
validation on load. `tests/test_playbooks.py` proves this by loading a temporary playbook
directory with an extra file.

```bash
python -c "from agent.playbooks import PlaybookLibrary; print(PlaybookLibrary().ids())"
```
