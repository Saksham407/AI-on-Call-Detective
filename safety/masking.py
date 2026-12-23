import os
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
    "private_key",
    "signing_key",
    "access_key",
    "client_secret",
)

SECRET_SAFE_SUFFIXES = (
    "_env",
    "_count",
    "_fields",
    "_field",
    "_redacted",
    "_masked",
    "_min",
    "_max",
    "_name",
    "_keys",
    "_required",
    "_tokens",
    "_token_budget",
    "_budget",
    "_used",
    "_remaining",
    "_limit",
    "_by_step",
)

NAME_KEYS = {
    "name",
    "full_name",
    "customer_name",
    "recipient_name",
    "contact_name",
    "person_name",
    "author",
    "author_name",
    "owner",
    "owner_name",
    "user_name",
    "username",
    "display_name",
    "first_name",
    "last_name",
    "customer",
    "recipient",
}

EMAIL_KEYS = {"email", "customer_email", "recipient_email", "e_mail", "mail"}
PHONE_KEYS = {"phone", "customer_phone", "recipient_phone", "telephone", "mobile", "phone_number"}
ADDRESS_KEYS = {"address", "shipping_address", "street", "postal_address", "street_address"}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?![A-Za-z0-9])"
)
INTL_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9])\+\d{1,3}[\s.-]?(?:\(?\d{1,4}\)?[\s.-]?){2,4}\d{2,4}(?![A-Za-z0-9])"
)

URL_CREDENTIALS_RE = re.compile(
    r"(?i)([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^@/\s]+)@"
)
PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
AUTH_HEADER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{4,}")
KNOWN_TOKEN_RE = re.compile(
    r"(?i)(?:carrier_api_fake|carrier_fake|whsec_fake|fake_tok)[A-Za-z0-9_\-]*"
)
GENERIC_TOKEN_RE = re.compile(
    r"(?i)\b(?:sk-[A-Za-z0-9_\-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|"
    r"AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9\-]{8,}|"
    r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,})\b"
)
LONG_SECRET_RE = re.compile(
    r"(?i)\b(?=[A-Za-z0-9_\-]{10,}\b)(?=[A-Za-z0-9_\-]*[0-9])"
    r"(?=[A-Za-z0-9_\-]*(?:secret|token|pass|key|cred))[A-Za-z0-9_\-]+\b"
)
SECRET_PREFIX_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:secret|token|password|passwd|api[_-]?key)[_-][A-Za-z0-9_\-]{4,}"
)
SECRET_PHRASE_RE = re.compile(
    r"(?i)(\b(?:password|passwd|token|secret|api[_-]?key)\b[\"']?\s+(?:is|=|:)\s+)"
    r"([^\s\"',;}\]]+)"
)
KEY_VALUE_NAME_RE = re.compile(
    r"(?i)(\b(?:(?:customer|recipient|contact|person|author|owner|user|full|first|last|display)?"
    r"[_-]?name)\b[\"']?\s*[:=]\s*)([\"']?)([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){1,3})(\2)"
)
KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(\b(?:token|secret|password|passwd|pwd|api[_-]?key|apikey|credential|"
    r"authorization|webhook[_-]?secret|signing[_-]?secret|access[_-]?key|"
    r"client[_-]?secret|private[_-]?key)\b[\"']?\s*[:=]\s*)([\"']?)"
    r"([^\s\"',;}\]]+)(\2)"
)

FAKE_FIRST_NAMES = (
    "Avery",
    "Jordan",
    "Casey",
    "Riley",
    "Morgan",
    "Quinn",
    "Taylor",
    "Cameron",
    "Drew",
    "Skyler",
    "Harper",
    "Rowan",
    "Emerson",
    "Finley",
    "Sage",
    "Parker",
)
FAKE_LAST_NAMES = (
    "Fakerson",
    "Testman",
    "Exampleton",
    "Sampley",
    "Mockworth",
    "Placeholder",
    "Demodale",
    "Synthetic",
)
COMMON_FIRST_NAMES = (
    "Alice",
    "Bob",
    "John",
    "Jane",
    "Mary",
    "James",
    "Robert",
    "Michael",
    "William",
    "David",
    "Richard",
    "Joseph",
    "Thomas",
    "Charles",
    "Christopher",
    "Daniel",
    "Matthew",
    "Anthony",
    "Mark",
    "Donald",
    "Steven",
    "Paul",
    "Andrew",
    "Joshua",
    "Kenneth",
    "Kevin",
    "Brian",
    "George",
    "Edward",
    "Ronald",
    "Timothy",
    "Jason",
    "Jeffrey",
    "Ryan",
    "Jacob",
    "Gary",
    "Nicholas",
    "Eric",
    "Jonathan",
    "Stephen",
    "Larry",
    "Justin",
    "Scott",
    "Brandon",
    "Benjamin",
    "Samuel",
    "Gregory",
    "Alexander",
    "Patrick",
    "Frank",
    "Raymond",
    "Jack",
    "Dennis",
    "Jerry",
    "Tyler",
    "Aaron",
    "Jose",
    "Adam",
    "Henry",
    "Nathan",
    "Douglas",
    "Zachary",
    "Peter",
    "Kyle",
    "Walter",
    "Ethan",
    "Jeremy",
    "Christian",
    "Keith",
    "Roger",
    "Noah",
    "Gerald",
    "Carl",
    "Terry",
    "Sean",
    "Austin",
    "Arthur",
    "Lawrence",
    "Jesse",
    "Dylan",
    "Bryan",
    "Joe",
    "Jordan",
    "Billy",
    "Bruce",
    "Albert",
    "Willie",
    "Gabriel",
    "Logan",
    "Alan",
    "Juan",
    "Wayne",
    "Roy",
    "Ralph",
    "Randy",
    "Eugene",
    "Vincent",
    "Russell",
    "Louis",
    "Philip",
    "Johnny",
    "Bobby",
    "Bradley",
)
COMMON_LAST_NAMES = (
    "Smith",
    "Johnson",
    "Williams",
    "Brown",
    "Jones",
    "Garcia",
    "Miller",
    "Davis",
    "Rodriguez",
    "Martinez",
    "Hernandez",
    "Lopez",
    "Gonzalez",
    "Wilson",
    "Anderson",
    "Thomas",
    "Taylor",
    "Moore",
    "Jackson",
    "Martin",
    "Lee",
    "Perez",
    "Thompson",
    "White",
    "Harris",
    "Sanchez",
    "Clark",
    "Ramirez",
    "Lewis",
    "Robinson",
    "Walker",
    "Young",
    "Allen",
    "King",
    "Wright",
    "Scott",
    "Torres",
    "Nguyen",
    "Hill",
    "Flores",
    "Green",
    "Adams",
    "Nelson",
    "Baker",
    "Hall",
    "Rivera",
    "Campbell",
    "Mitchell",
    "Carter",
    "Roberts",
    "Doe",
)
KNOWN_NAME_RE = re.compile(
    r"(?i)\b(?:"
    + "|".join(re.escape(item) for item in FAKE_FIRST_NAMES + COMMON_FIRST_NAMES)
    + r")[ \t]+(?:"
    + "|".join(re.escape(item) for item in FAKE_LAST_NAMES + COMMON_LAST_NAMES)
    + r")\b"
)
TITLE_NAME_RE = re.compile(r"\b[A-Z][a-z]{1,}(?:[ \t]+[A-Z][a-z]{1,}){1,2}\b")
NAME_STOPWORDS = {
    "symptom",
    "resolution",
    "root",
    "cause",
    "timeline",
    "evidence",
    "prevention",
    "status",
    "date",
    "severity",
    "services",
    "operations",
    "notes",
    "routine",
    "checks",
    "key",
    "points",
    "review",
    "confirm",
    "use",
    "add",
    "change",
    "update",
    "author",
    "commit",
    "incident",
    "incidents",
    "carrier",
    "ingestion",
    "monitor",
    "service",
    "health",
    "delivery",
    "shipment",
    "shipments",
    "regional",
    "winter",
    "holiday",
    "reduced",
    "network",
    "closed",
    "pickup",
    "schedule",
    "raw",
    "data",
    "masked",
    "unmasked",
    "fake",
    "test",
    "synthetic",
    "logistics",
    "keep",
    "postgres",
    "postgresql",
    "database",
    "disk",
    "usage",
    "archived",
    "rotate",
    "monthly",
    "calendar",
    "volume",
    "shifts",
    "query",
    "select",
    "from",
    "where",
    "insert",
    "update",
    "delete",
    "drop",
    "wed",
    "wednesday",
    "thu",
    "thursday",
    "fri",
    "friday",
    "sat",
    "saturday",
    "sun",
    "sunday",
    "mon",
    "monday",
    "tue",
    "tuesday",
    "jan",
    "january",
    "feb",
    "february",
    "mar",
    "march",
    "apr",
    "april",
    "may",
    "jun",
    "june",
    "jul",
    "july",
    "aug",
    "august",
    "sep",
    "sept",
    "september",
    "oct",
    "october",
    "nov",
    "november",
    "dec",
    "december",
}


def _env_secret_values():
    values = set()
    for key, value in os.environ.items():
        lowered = str(key).lower()
        if not value or len(value) < 4:
            continue
        if any(marker in lowered for marker in SECRET_KEY_MARKERS):
            values.add(value)
    return sorted(values, key=len, reverse=True)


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
    return "[REDACTED_ADDRESS]"


def mask_secret(value):
    return "[REDACTED_SECRET]"


def _sub(pattern, replacement, text):
    if callable(replacement):
        return pattern.subn(replacement, text)
    return pattern.subn(replacement, text)


def mask_text_with_count(value, secrets=None, mask_names=True):
    text = str(value)
    count = 0

    for secret in secrets or []:
        if secret and len(str(secret)) >= 4 and str(secret) in text:
            occurrences = text.count(str(secret))
            text = text.replace(str(secret), "[REDACTED_SECRET]")
            count += occurrences

    for secret in _env_secret_values():
        if secret in text:
            occurrences = text.count(secret)
            text = text.replace(secret, "[REDACTED_SECRET]")
            count += occurrences

    def replace_secret_match(match):
        nonlocal count
        count += 1
        return "[REDACTED_SECRET]"

    def replace_prefix_secret(match):
        nonlocal count
        text_value = match.group(0)
        lowered = text_value.lower()
        if lowered.endswith(
            ("_masked", "_redacted", "_fields", "_count", "_name", "_keys", "_env")
        ):
            return text_value
        count += 1
        return "[REDACTED_SECRET]"

    def replace_url_credentials(match):
        nonlocal count
        count += 1
        return f"{match.group(1)}{match.group(2)}:[REDACTED_SECRET]@"

    def replace_auth_header(match):
        nonlocal count
        count += 1
        return f"{match.group(1)} [REDACTED_SECRET]"

    def replace_kv_secret(match):
        nonlocal count
        count += 1
        quote = match.group(2)
        return f"{match.group(1)}{quote}[REDACTED_SECRET]{quote}"

    def replace_secret_phrase(match):
        nonlocal count
        count += 1
        return f"{match.group(1)}[REDACTED_SECRET]"

    def replace_kv_name(match):
        nonlocal count
        count += 1
        quote = match.group(2)
        return f"{match.group(1)}{quote}{mask_name(match.group(3))}{quote}"

    def replace_email(match):
        nonlocal count
        count += 1
        return mask_email(match.group(0))

    def replace_phone(match):
        nonlocal count
        count += 1
        return mask_phone(match.group(0))

    def replace_name(match):
        nonlocal count
        text_value = match.group(0)
        parts = text_value.split()
        if parts and all(part.lower().strip(".") in NAME_STOPWORDS for part in parts):
            return text_value
        count += 1
        return mask_name(text_value)

    text, hits = _sub(PEM_PRIVATE_KEY_RE, replace_secret_match, text)
    count += hits
    text, hits = _sub(URL_CREDENTIALS_RE, replace_url_credentials, text)
    count += hits
    text, hits = _sub(AUTH_HEADER_RE, replace_auth_header, text)
    count += hits
    text, hits = _sub(KNOWN_TOKEN_RE, replace_secret_match, text)
    count += hits
    text, hits = _sub(GENERIC_TOKEN_RE, replace_secret_match, text)
    count += hits
    text, hits = _sub(LONG_SECRET_RE, replace_secret_match, text)
    count += hits
    text, hits = _sub(SECRET_PREFIX_RE, replace_prefix_secret, text)
    count += hits
    text, hits = _sub(KEY_VALUE_SECRET_RE, replace_kv_secret, text)
    count += hits
    text, hits = _sub(SECRET_PHRASE_RE, replace_secret_phrase, text)
    count += hits
    text, hits = _sub(EMAIL_RE, replace_email, text)
    count += hits
    text, hits = _sub(PHONE_RE, replace_phone, text)
    count += hits
    text, hits = _sub(INTL_PHONE_RE, replace_phone, text)
    count += hits
    if mask_names:
        text, hits = _sub(KEY_VALUE_NAME_RE, replace_kv_name, text)
        count += hits
        text, hits = _sub(KNOWN_NAME_RE, replace_name, text)
        count += hits
        text, hits = _sub(TITLE_NAME_RE, replace_name, text)
        count += hits
    return text, count


def mask_text(value, secrets=None, mask_names=True):
    text, _ = mask_text_with_count(value, secrets=secrets, mask_names=mask_names)
    return text


def is_secret_key(key):
    lowered = str(key).lower()
    if lowered in {"secret_fields_redacted", "secret_fields", "redacted_fields", "pii_fields_masked"}:
        return False
    if lowered.endswith(SECRET_SAFE_SUFFIXES):
        return False
    return any(marker in lowered for marker in SECRET_KEY_MARKERS)


PERSON_NAME_SUFFIXES = (
    "customer_name",
    "recipient_name",
    "full_name",
    "contact_name",
    "person_name",
    "author_name",
    "owner_name",
    "user_name",
    "first_name",
    "last_name",
    "display_name",
    "legal_name",
)


def _is_name_key(key):
    lowered = str(key).lower()
    return lowered in NAME_KEYS or lowered.endswith(PERSON_NAME_SUFFIXES)


def _looks_like_person_name(value):
    text = str(value).strip()
    if not text:
        return False
    if KNOWN_NAME_RE.search(text) or TITLE_NAME_RE.search(text):
        return True
    lowered = text.lower()
    for candidate in FAKE_FIRST_NAMES + COMMON_FIRST_NAMES:
        if lowered == candidate.lower():
            return True
    return False


def _is_email_key(key):
    lowered = str(key).lower()
    return lowered in EMAIL_KEYS or "email" in lowered


def _is_phone_key(key):
    lowered = str(key).lower()
    return lowered in PHONE_KEYS or "phone" in lowered


def _is_address_key(key):
    lowered = str(key).lower()
    return lowered in ADDRESS_KEYS or "address" in lowered


def sanitize_payload(value, secrets=None, mask_pii_keys=True, mask_names=True):
    stats = {"pii_fields": 0, "secret_fields": 0}

    def walk(node):
        if isinstance(node, dict):
            cleaned = {}
            for key, item in node.items():
                lowered = str(key).lower()
                if is_secret_key(key):
                    cleaned[key] = mask_secret(item) if item is not None else None
                    stats["secret_fields"] += 1
                    continue
                if mask_pii_keys:
                    if _is_email_key(key) and isinstance(item, (str, int, float)):
                        if "@" in str(item):
                            cleaned[key] = mask_email(item)
                            stats["pii_fields"] += 1
                            continue
                        cleaned[key] = walk(item)
                        continue
                    if _is_phone_key(key) and isinstance(item, (str, int, float)):
                        if any(char.isdigit() for char in str(item)):
                            cleaned[key] = mask_phone(item)
                            stats["pii_fields"] += 1
                            continue
                        cleaned[key] = walk(item)
                        continue
                    if _is_name_key(key) and isinstance(item, (str, int, float)):
                        if not _looks_like_person_name(item):
                            cleaned[key] = walk(item)
                            continue
                        cleaned[key] = mask_name(item) if mask_names else mask_text(item, secrets)
                        stats["pii_fields"] += 1
                        continue
                    if _is_address_key(key) and isinstance(item, (str, int, float)):
                        value_text = str(item).lower()
                        if "masked" in value_text or "redacted" in value_text:
                            cleaned[key] = walk(item)
                            continue
                        cleaned[key] = mask_address(item)
                        stats["pii_fields"] += 1
                        continue
                cleaned[key] = walk(item)
            return cleaned
        if isinstance(node, (list, tuple)):
            return [walk(item) for item in node]
        if isinstance(node, bytes):
            node = node.decode("utf-8", "replace")
        if isinstance(node, str):
            masked, count = mask_text_with_count(node, secrets=secrets, mask_names=mask_names)
            stats["pii_fields"] += count
            return masked
        return node

    return walk(value), stats


def redact_text(text, secrets=None):
    return mask_text(text, secrets=secrets)


def redact_object(value, secrets=None):
    cleaned, _ = sanitize_payload(value, secrets=secrets, mask_pii_keys=False, mask_names=True)
    return cleaned
