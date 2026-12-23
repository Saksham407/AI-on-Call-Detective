import re
from decimal import Decimal, InvalidOperation


NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9_.])")


def normalize_number(value):
    text = str(value).strip().replace(",", "")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return text
    if number == number.to_integral_value():
        return str(number.quantize(Decimal(1)))
    return format(number.normalize(), "f")


def extract_numbers_with_raw(text):
    results = []
    for match in NUMBER_RE.finditer(str(text or "")):
        raw = match.group(0)
        results.append((raw, normalize_number(raw)))
    return results


def extract_numbers(text):
    return [canonical for _, canonical in extract_numbers_with_raw(text)]


def collect_numbers(value):
    numbers = set()
    if isinstance(value, bool) or value is None:
        return numbers
    if isinstance(value, (int, float, Decimal)):
        numbers.add(normalize_number(value))
        return numbers
    if isinstance(value, str):
        numbers.update(extract_numbers(value))
        return numbers
    if isinstance(value, dict):
        for item in value.values():
            numbers.update(collect_numbers(item))
        return numbers
    if isinstance(value, (list, tuple, set)):
        for item in value:
            numbers.update(collect_numbers(item))
        return numbers
    numbers.update(extract_numbers(str(value)))
    return numbers


def unwrap_content(content):
    if isinstance(content, dict) and "data" in content and isinstance(content["data"], dict):
        inner = content["data"]
        if "records" in inner or "datasets" in inner or "sources" in inner or "path" in content:
            return inner
    return content


def extract_failed_checks(content):
    content = unwrap_content(content)
    records = content.get("records") if isinstance(content, dict) else None
    if not isinstance(records, list):
        return []
    failed = []
    for record in records:
        if not isinstance(record, dict):
            continue
        name = record.get("metric_name") or record.get("check") or record.get("name")
        metric_value = record.get("metric_value")
        if metric_value is None:
            metric_value = record.get("observed")
        if metric_value is None:
            metric_value = record.get("value")
        threshold = record.get("threshold")
        passed = record.get("passed")
        if passed is True:
            continue
        if name is None and metric_value is None and threshold is None:
            continue
        failed.append(
            {
                "metric_name": str(name) if name is not None else "",
                "metric_value": metric_value,
                "threshold": threshold,
                "passed": passed,
            }
        )
    return failed


def parse_setting_from_diff(diff_text, key, current_value):
    key_name = str(key or "").split(".")[-1]
    current = normalize_number(current_value)
    added = []
    removed = []
    for line in str(diff_text or "").splitlines():
        if not line or line[0] not in "+-":
            continue
        if line.startswith(("+++", "---")):
            continue
        body = line[1:]
        match = re.match(
            rf"^\s*[\"']?{re.escape(key_name)}[\"']?\s*:\s*(.+?)\s*$", body
        )
        if not match:
            continue
        value = match.group(1).split("#", 1)[0].strip().strip("\"'")
        if line[0] == "+":
            added.append(value)
        else:
            removed.append(value)
    for value in added:
        if normalize_number(value) == current:
            return {
                "introduced": True,
                "current_value": str(current_value),
                "previous_value": removed[0] if removed else None,
            }
    return {"introduced": False, "current_value": str(current_value)}


def verify_root_cause_numbers(
    root_cause,
    evidence_by_id,
    cited_evidence_ids,
    failed_checks=None,
    settings=None,
):
    text_fields = [
        ("summary", getattr(root_cause, "summary", "")),
        ("component", getattr(root_cause, "component", "")),
        ("mechanism", getattr(root_cause, "mechanism", "")),
        ("trigger", getattr(root_cause, "trigger", "")),
    ]
    combined_text = "\n".join(str(value or "") for _, value in text_fields)

    cited_numbers = set()
    for evidence_id in cited_evidence_ids or []:
        evidence = evidence_by_id.get(evidence_id)
        if not evidence:
            continue
        content = evidence.get("masked_content", evidence.get("content"))
        cited_numbers.update(collect_numbers(content))

    errors = []
    for field_name, text in text_fields:
        for raw, canonical in extract_numbers_with_raw(text):
            if canonical not in cited_numbers:
                errors.append(
                    f"number {raw} in root_cause.{field_name} is not present in cited evidence"
                )

    failed_checks = failed_checks or []
    thresholds = {
        normalize_number(item["threshold"])
        for item in failed_checks
        if item.get("threshold") is not None
    }
    metric_values = {
        normalize_number(item["metric_value"])
        for item in failed_checks
        if item.get("metric_value") is not None
    }

    if thresholds:
        for match in re.finditer(
            r"threshold\s*(?:of|is|was|=|:|at)?\s*([\d][\d,]*(?:\.\d+)?)",
            combined_text,
            re.IGNORECASE,
        ):
            number = normalize_number(match.group(1))
            if number not in thresholds:
                errors.append(
                    f"threshold number {match.group(1)} does not match failed-check thresholds {sorted(thresholds)}"
                )
        for match in re.finditer(
            r"([\d][\d,]*(?:\.\d+)?)\s*(?:rows?\s+)?threshold",
            combined_text,
            re.IGNORECASE,
        ):
            number = normalize_number(match.group(1))
            if number not in thresholds:
                errors.append(
                    f"threshold number {match.group(1)} does not match failed-check thresholds {sorted(thresholds)}"
                )

    if metric_values:
        for match in re.finditer(
            r"metric_value\s*(?:of|is|was|=|:)?\s*([\d][\d,]*(?:\.\d+)?)",
            combined_text,
            re.IGNORECASE,
        ):
            number = normalize_number(match.group(1))
            if number not in metric_values:
                errors.append(
                    f"metric_value number {match.group(1)} does not match failed-check values {sorted(metric_values)}"
                )

    for check in failed_checks:
        name = str(check.get("metric_name") or "").strip()
        if not name:
            continue
        expected_threshold = (
            normalize_number(check["threshold"])
            if check.get("threshold") is not None
            else None
        )
        expected_value = (
            normalize_number(check["metric_value"])
            if check.get("metric_value") is not None
            else None
        )
        pattern = (
            rf"{re.escape(name)}\s*"
            r"(?:=|:|is|was|of|recorded|reported|observed|produced)?\s*"
            r"(?:threshold\s*)?([\d][\d,]*(?:\.\d+)?)"
        )
        for match in re.finditer(pattern, combined_text, re.IGNORECASE):
            number = normalize_number(match.group(1))
            segment = match.group(0).lower()
            if "threshold" in segment:
                allowed = {expected_threshold} if expected_threshold else thresholds
            elif expected_value is not None:
                allowed = {expected_value}
            else:
                allowed = {expected_threshold} if expected_threshold else set()
            allowed = {item for item in allowed if item}
            if allowed and number not in allowed:
                errors.append(
                    f"{name} number {match.group(1)} does not match the failed-check quantity {sorted(allowed)}"
                )

    for setting in settings or []:
        setting_path = str(setting.get("setting_path") or "")
        key_name = setting_path.split(".")[-1]
        if not key_name or setting.get("value") is None:
            continue
        expected = normalize_number(setting.get("value"))
        pattern = (
            rf"{re.escape(key_name)}\s*(?:=|:|is|was|of)?\s*"
            r"([\d][\d,]*(?:\.\d+)?)"
        )
        for match in re.finditer(pattern, combined_text, re.IGNORECASE):
            number = normalize_number(match.group(1))
            if number != expected:
                errors.append(
                    f"{key_name} value {match.group(1)} does not match current value {setting.get('value')}"
                )

    if errors:
        raise ValueError("; ".join(dict.fromkeys(errors)))
    return True
