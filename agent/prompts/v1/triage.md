Triage the incident context below.

Context:
$context_json

Return JSON with exactly these fields:
{
  "incident_summary": "short factual summary",
  "primary_symptom": "primary observed symptom",
  "affected_components": ["component names or identifiers mentioned in the context"],
  "initial_hypothesis_areas": ["generic failure areas worth testing"],
  "recommended_connectors": ["connector names from the supplied connector list that may help"]
}
