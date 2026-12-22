# Fault Harness

Fault injection CLI for the local platform runtime.

```powershell
python faults/cli.py list
python faults/cli.py inject <name>
python faults/cli.py reset
```

`inject` first restores the clean baseline, applies the selected fault to the real
platform runtime, syncs the runtime repository at `runtime/platform-repo` with neutral
commit messages, restarts the affected services, and waits for the pipeline to settle.
`reset` tears down the stack and volumes, restores platform source from the root
repository HEAD, recreates the baseline runtime repository, and starts a healthy clean
pipeline with zero monitor signals.

Expected answers live only under `eval/ground_truth/`.

## Available names

- `upstream_field_renamed`
- `sql_join_duplicates`
- `revoked_db_permission`
- `api_rate_limit_retries`
- `bad_config_value`
- `duplicate_malformed_source`
- `holiday_false_alarm`
