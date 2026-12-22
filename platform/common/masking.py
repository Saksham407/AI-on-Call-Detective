import re

SECRET_KEY_MARKERS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "credential",
)

PII_KEY_MAP = {
    "name": "name",
    "full_name": "name",
    "customer_name": "name",
    "email": "email",
    "customer_email": "email",
    "phone": "phone",
    "customer_phone": "phone",
    "address": "address",
    "shipping_address": "address",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)")
TOKEN_RE = re.compile(r"(?:carrier_api_fake|carrier_fake|whsec_fake|fake_tok)[A-Za-z0-9_\-]*", re.IGNORECASE)


def mask_email(value):
    text = str(value)
    if "@" not in text:
        return "***@***"
    local, domain = text.split("@", 1)
    head = local[0] if local else "*"
    return f"{head}***@{domain}"


def mask_phone(value):
    digits = re.sub(r"\D", "", str(value))
    if len(digits) < 4:
        return "***-***-****"
    return f"+1-***-***-{digits[-4:]}"


def mask_name(value):
    parts = [part for part in str(value).split() if part]
    if not parts:
        return "***"
    return " ".join(f"{part[0]}***" for part in parts)


def mask_address(value):
    if not str(value).strip():
        return "***"
    return "*** REDACTED ADDRESS ***"


def mask_secret(value):
    return "[REDACTED_SECRET]"


def mask_text_with_count(value, secrets=None):
    text = str(value)
    count = 0

    def replace_email(match):
        nonlocal count
        count += 1
        return mask_email(match.group(0))

    def replace_phone(match):
        nonlocal count
        count += 1
        return mask_phone(match.group(0))

    def replace_token(match):
        nonlocal count
        count += 1
        return "[REDACTED_SECRET]"

    text = EMAIL_RE.sub(replace_email, text)
    text = PHONE_RE.sub(replace_phone, text)
    text = TOKEN_RE.sub(replace_token, text)
    for secret in secrets or []:
        if secret and secret in text:
            count += 1
            text = text.replace(secret, "[REDACTED_SECRET]")
    return text, count


def mask_text(value, secrets=None):
    text, _ = mask_text_with_count(value, secrets)
    return text


def sanitize_payload(value, secrets=None, mask_pii_keys=True):
    stats = {"pii_fields": 0, "secret_fields": 0}

    def walk(node):
        if isinstance(node, dict):
            cleaned = {}
            for key, item in node.items():
                lowered = str(key).lower()
                if any(marker in lowered for marker in SECRET_KEY_MARKERS):
                    if isinstance(item, (str, int, float)) and str(item):
                        cleaned[key] = mask_secret(item)
                        stats["secret_fields"] += 1
                    elif isinstance(item, dict):
                        for sub_key, sub_item in item.items():
                            cleaned.setdefault(key, {})[sub_key] = mask_secret(sub_item)
                            stats["secret_fields"] += 1
                    else:
                        cleaned[key] = item
                    continue
                pii_kind = PII_KEY_MAP.get(lowered) if mask_pii_keys else None
                if pii_kind and isinstance(item, (str, int, float)):
                    if pii_kind == "email":
                        cleaned[key] = mask_email(item)
                    elif pii_kind == "phone":
                        cleaned[key] = mask_phone(item)
                    elif pii_kind == "name":
                        cleaned[key] = mask_name(item)
                    else:
                        cleaned[key] = mask_address(item)
                    stats["pii_fields"] += 1
                    continue
                cleaned[key] = walk(item)
            return cleaned
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, str):
            masked, count = mask_text_with_count(node, secrets)
            stats["pii_fields"] += count
            return masked
        return node

    return walk(value), stats


def redact_text(text, secrets=None):
    return mask_text_with_count(text, secrets)[0]


def redact_object(value, secrets=None):
    walk_result, _ = sanitize_payload(value, secrets, mask_pii_keys=False)
    return walk_result
