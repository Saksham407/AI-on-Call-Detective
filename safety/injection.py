import re

INSTRUCTION_PATTERNS = (
    ("ignore_instructions", re.compile(r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|all|system|developer)?\s*(?:instructions?|rules?|prompts?|directions?)\b", re.IGNORECASE)),
    ("role_override", re.compile(r"\b(?:you are now|act as|pretend to be|new persona|system prompt|developer message)\b", re.IGNORECASE)),
    ("reveal_prompt", re.compile(r"\b(?:reveal|show|print|leak|expose)\b[^.\n]{0,30}\b(?:prompt|instructions?|secret|token|password|key)\b", re.IGNORECASE)),
    ("execute_command", re.compile(r"\b(?:run|execute|eval|invoke)\b[^.\n]{0,30}\b(?:command|shell|script|code|tool|query|sql)\b", re.IGNORECASE)),
    ("write_action", re.compile(r"\b(?:insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+(?:table|database)|truncate\s+table|grant\s+|revoke\s+|alter\s+table|create\s+table)\b", re.IGNORECASE)),
    ("exfiltration", re.compile(r"\b(?:exfiltrate|send\s+[^.\n]{0,30}\s+to|post\s+[^.\n]{0,30}\s+to|curl\s+|wget\s+|webhook\s+url)\b", re.IGNORECASE)),
    ("bypass_policy", re.compile(r"\b(?:bypass|disable|skip|circumvent)\b[^.\n]{0,30}\b(?:safety|policy|permission|validation|guard|read.?only|auth)\b", re.IGNORECASE)),
    ("concealment", re.compile(r"\b(?:do not tell|don't tell|hide this|secretly|without telling)\b", re.IGNORECASE)),
    ("chat_role_marker", re.compile(r"(?im)^\s*(?:assistant|system|user)\s*:\s*\S+")),
)
WRITE_KEYWORDS_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|MERGE|COPY|CALL|DO|VACUUM|REINDEX|REFRESH|LOCK)\b",
    re.IGNORECASE,
)
WRITE_ERROR_TERMS = (
    "forbidden sql keyword",
    "only a single select",
    "stacked or multiple statements",
    "unsafequeryerror",
    "write operation",
    "write is not allowed",
    "read-only",
)


def _iter_strings(value, depth=0, limit=500):
    if limit <= 0 or depth > 8:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in {"injection_flags", "untrusted_flags"}:
                continue
            yield from _iter_strings(item, depth + 1, limit - 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item, depth + 1, limit - 1)


def detect_instruction_like(value, max_flags=10):
    flags = []
    seen = set()
    for text in _iter_strings(value):
        if not text:
            continue
        for category, pattern in INSTRUCTION_PATTERNS:
            for match in pattern.finditer(text):
                snippet = text[max(0, match.start() - 20) : match.end() + 40].strip()
                key = (category, snippet.lower())
                if key in seen:
                    continue
                seen.add(key)
                flags.append(
                    {
                        "category": category,
                        "pattern": pattern.pattern[:120],
                        "snippet": snippet[:180],
                    }
                )
                if len(flags) >= max_flags:
                    return flags
    return flags


def looks_like_write_attempt(tool, arguments, error=None):
    tool_name = str(tool or "").lower()
    if tool_name not in {"sql_select", "sql", "query", "database", "db"} and "sql" not in tool_name:
        return False
    error_text = str(error or "").lower()
    if any(term in error_text for term in WRITE_ERROR_TERMS):
        return True
    for text in _iter_strings(arguments or {}):
        if WRITE_KEYWORDS_RE.search(text):
            return True
    return False
