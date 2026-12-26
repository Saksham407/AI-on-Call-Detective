import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent.schemas import FailureDomain

PLAYBOOKS_DIR = Path(__file__).resolve().parent / "playbooks"
FALLBACK_ID = "generic_fallback"
MAX_SELECTED_PLAYBOOKS = 2
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class PlaybookTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str = Field(min_length=1)
    description: str = Field(min_length=1)
    expected: str = Field(min_length=1)


class PlaybookHypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    failure_domain: FailureDomain
    component_hint: str = ""
    mechanism: str = Field(min_length=1)
    trigger_hint: str = ""
    prior: float = Field(ge=0.0, le=1.0)
    confirming_test: PlaybookTest
    disproving_test: PlaybookTest


class EvidenceStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order: int = Field(ge=1)
    connector: str = Field(min_length=1)
    purpose: str = Field(min_length=1)
    arguments_hint: dict[str, Any] = Field(default_factory=dict)
    expected_observations: list[str] = Field(min_length=1)
    discriminates: list[str] = Field(default_factory=list)


class Playbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    id: str
    title: str = Field(min_length=1)
    failure_domain: FailureDomain
    description: str = Field(min_length=1)
    symptom_features: list[str] = Field(min_length=1)
    competing_hypotheses: list[PlaybookHypothesis] = Field(min_length=2)
    evidence_to_collect: list[EvidenceStep] = Field(min_length=1)
    look_alike_causes: list[str] = Field(min_length=1)
    symptom_vs_cause: str = Field(min_length=1)
    severity_hints: list[str] = Field(min_length=1)
    missing_to_report: list[str] = Field(min_length=1)
    upstream_inspection_triggers: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value):
        if not ID_RE.match(value):
            raise ValueError("playbook id must be lower snake case")
        return value

    @model_validator(mode="after")
    def _validate_internal(self):
        hypothesis_ids = [item.id for item in self.competing_hypotheses]
        if len(set(hypothesis_ids)) != len(hypothesis_ids):
            raise ValueError("hypothesis ids must be unique within a playbook")
        orders = [item.order for item in self.evidence_to_collect]
        if len(set(orders)) != len(orders):
            raise ValueError("evidence_to_collect orders must be unique")
        for step in self.evidence_to_collect:
            unknown = [item for item in step.discriminates if item not in hypothesis_ids]
            if unknown:
                raise ValueError(
                    f"evidence step references unknown hypothesis ids: {', '.join(unknown)}"
                )
        return self


def _load_yaml(path):
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


class PlaybookLibrary:
    def __init__(self, root=None):
        self.root = Path(root) if root else PLAYBOOKS_DIR
        self._playbooks = None

    def load(self):
        if self._playbooks is not None:
            return dict(self._playbooks)
        if not self.root.is_dir():
            raise FileNotFoundError(f"playbook directory not found: {self.root}")
        playbooks = {}
        for path in sorted(self.root.glob("*.yaml")):
            if path.name == "failure_domains.yaml":
                continue
            raw = _load_yaml(path)
            playbook = Playbook.model_validate(raw)
            if playbook.id != path.stem:
                raise ValueError(
                    f"playbook id {playbook.id!r} must match filename {path.name!r}"
                )
            if playbook.id in playbooks:
                raise ValueError(f"duplicate playbook id: {playbook.id}")
            playbooks[playbook.id] = playbook
        if FALLBACK_ID not in playbooks:
            raise ValueError(f"missing required playbook: {FALLBACK_ID}")
        self._playbooks = playbooks
        return dict(playbooks)

    def get(self, playbook_id):
        return self.load().get(playbook_id)

    def ids(self):
        return sorted(self.load().keys())

    def upstream_inspection_triggers(self):
        triggers = []
        for playbook in self.load().values():
            for term in playbook.upstream_inspection_triggers:
                cleaned = str(term or "").strip().lower()
                if cleaned and cleaned not in triggers:
                    triggers.append(cleaned)
        return triggers

    def catalog(self):
        items = []
        for playbook in self.load().values():
            items.append(
                {
                    "id": playbook.id,
                    "title": playbook.title[:60],
                    "failure_domain": playbook.failure_domain.value,
                    "symptom_features": [item[:80] for item in playbook.symptom_features[:2]],
                }
            )
        return sorted(items, key=lambda item: item["id"])

    def select(self, requested_ids=None, symptom="", hypothesis_areas=None, max_selected=None):
        limit = int(max_selected or MAX_SELECTED_PLAYBOOKS)
        limit = max(1, min(limit, MAX_SELECTED_PLAYBOOKS))
        playbooks = self.load()
        chosen = []
        for item in requested_ids or []:
            playbook = playbooks.get(str(item))
            if playbook is not None and playbook.id not in chosen:
                chosen.append(playbook.id)
            if len(chosen) >= limit:
                break
        if chosen:
            if FALLBACK_ID in chosen and len(chosen) > 1:
                chosen = [item for item in chosen if item != FALLBACK_ID]
            return [playbooks[item] for item in chosen[:limit]]
        scored = []
        text = " ".join(
            [str(symptom or "")]
            + [str(item) for item in (hypothesis_areas or [])]
        ).lower()
        for playbook in playbooks.values():
            if playbook.id == FALLBACK_ID:
                continue
            score = _match_score(playbook, text)
            if score > 0:
                scored.append((score, playbook.id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        if not scored or scored[0][0] < 0.5:
            return [playbooks[FALLBACK_ID]]
        selected = [scored[0][1]]
        if len(scored) > 1 and scored[1][0] >= 0.5 and scored[0][0] - scored[1][0] <= 0.25:
            selected.append(scored[1][1])
        return [playbooks[item] for item in selected[:limit]]

    def compact(self, playbook, detail="full"):
        if detail == "brief":
            return {
                "id": playbook.id,
                "version": playbook.version,
                "failure_domain": playbook.failure_domain.value,
                "hypothesis_ids": [item.id for item in playbook.competing_hypotheses[:3]],
                "look_alike_causes": [item[:70] for item in playbook.look_alike_causes[:2]],
                "symptom_vs_cause": playbook.symptom_vs_cause[:110],
                "severity_hints": [item[:80] for item in playbook.severity_hints[:2]],
                "missing_to_report": [item[:80] for item in playbook.missing_to_report[:2]],
            }
        return {
            "id": playbook.id,
            "version": playbook.version,
            "failure_domain": playbook.failure_domain.value,
            "symptom_features": [item[:80] for item in playbook.symptom_features[:3]],
            "competing_hypotheses": [
                {
                    "id": item.id,
                    "statement": item.statement[:100],
                    "failure_domain": item.failure_domain.value,
                    "component_hint": item.component_hint[:50],
                    "prior": item.prior,
                    "confirm": [
                        item.confirming_test.connector,
                        item.confirming_test.description[:70],
                    ],
                    "disprove": [
                        item.disproving_test.connector,
                        item.disproving_test.description[:70],
                    ],
                }
                for item in playbook.competing_hypotheses[:3]
            ],
            "evidence_to_collect": [
                {
                    "order": item.order,
                    "connector": item.connector,
                    "purpose": item.purpose[:70],
                    "discriminates": item.discriminates[:4],
                }
                for item in sorted(playbook.evidence_to_collect, key=lambda step: step.order)[:4]
            ],
            "look_alike_causes": [item[:90] for item in playbook.look_alike_causes[:2]],
            "symptom_vs_cause": playbook.symptom_vs_cause[:115],
            "severity_hints": [item[:90] for item in playbook.severity_hints[:2]],
            "missing_to_report": [item[:90] for item in playbook.missing_to_report[:2]],
        }


def _tokens(text):
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(text or "").lower())
        if len(token) >= 3
    }


def _match_score(playbook, text):
    haystack = _tokens(text)
    if not haystack:
        return 0.0
    best = 0.0
    matches = 0
    for feature in playbook.symptom_features:
        needle = _tokens(feature)
        if not needle:
            continue
        common = needle & haystack
        if len(common) < 2:
            continue
        coverage = len(common) / min(len(needle), len(haystack))
        if coverage >= 0.5:
            matches += 1
        best = max(best, coverage)
    if best < 0.5:
        return best
    return min(1.0, best + 0.1 * max(0, matches - 1))


def select_playbooks(requested_ids=None, symptom="", hypothesis_areas=None, library=None, max_selected=None):
    lib = library or PlaybookLibrary()
    return lib.select(
        requested_ids=requested_ids,
        symptom=symptom,
        hypothesis_areas=hypothesis_areas,
        max_selected=max_selected,
    )


def playbook_context(playbooks, library=None, detail="full"):
    lib = library or PlaybookLibrary()
    items = [lib.compact(item, detail=detail) for item in (playbooks or [])]
    return {
        "selected_playbooks": items,
        "playbook_guidance": (
            "Generic guidance, not proof. Use as hints; keep competing hypotheses; any "
            "connector is allowed. Past incidents are hints, not proof."
        ),
    }
