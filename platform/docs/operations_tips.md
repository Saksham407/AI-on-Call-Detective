# Operations Notes

Routine checks for the logistics pipeline. These notes are informational and are not
incident-specific.

- Review `artifacts/pipeline_status.json` after each scheduled run.
- Keep Postgres disk usage below 75% and rotate archived logs monthly.
- Confirm the carrier API health endpoint before investigating data differences.
- Use the calendar in `config/calendar.yaml` when interpreting daily volume shifts.
