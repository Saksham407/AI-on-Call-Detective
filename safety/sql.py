import re


class SqlValidationError(ValueError):
    pass


FORBIDDEN_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "COPY",
    "CALL",
    "DO",
    "MERGE",
    "VACUUM",
    "ANALYZE",
    "LOCK",
    "SET",
    "RESET",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    "PREPARE",
    "EXECUTE",
    "DEALLOCATE",
    "LISTEN",
    "UNLISTEN",
    "NOTIFY",
    "LOAD",
    "DISCARD",
    "CHECKPOINT",
    "CLUSTER",
    "REINDEX",
    "REFRESH",
    "SECURITY",
    "INTO",
    "RETURNING",
    "IMPORT",
    "REASSIGN",
    "OWNER",
    "RENAME",
    "ATTACH",
    "DETACH",
    "PRAGMA",
}

DANGEROUS_FUNCTIONS = {
    "PG_READ_FILE",
    "PG_READ_BINARY_FILE",
    "PG_LS_DIR",
    "PG_STAT_FILE",
    "PG_SLEEP",
    "PG_TERMINATE_BACKEND",
    "PG_CANCEL_BACKEND",
    "PG_RELOAD_CONF",
    "PG_ROTATE_LOGFILE",
    "PG_SWITCH_WAL",
    "PG_CREATE_RESTORE_POINT",
    "PG_START_BACKUP",
    "PG_STOP_BACKUP",
    "LO_IMPORT",
    "LO_EXPORT",
    "LO_GET",
    "LO_PUT",
    "LO_UNLINK",
    "DBLINK",
    "DBLINK_EXEC",
    "DBLINK_CONNECT",
    "SET_CONFIG",
    "NEXTVAL",
    "SETVAL",
    "CURRVAL",
    "LASTVAL",
    "QUERY_TO_XML",
    "QUERY_TO_XMLSCHEMA",
    "DATABASE_TO_XML",
    "TABLE_TO_XML",
    "CURSOR_TO_XML",
}

DOLLAR_QUOTE_RE = re.compile(r"\$[A-Za-z_0-9]*\$")
WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def _tokenize(sql):
    if not isinstance(sql, str):
        raise SqlValidationError("SQL must be a string")
    if "\x00" in sql:
        raise SqlValidationError("SQL contains NUL byte")
    tokens = []
    length = len(sql)
    index = 0
    while index < length:
        char = sql[index]
        nxt = sql[index + 1] if index + 1 < length else ""
        if char.isspace():
            index += 1
            continue
        if char == "-" and nxt == "-":
            newline = sql.find("\n", index + 2)
            if newline == -1:
                break
            index = newline + 1
            continue
        if char == "/" and nxt == "*":
            depth = 1
            index += 2
            while index < length and depth > 0:
                if sql[index] == "/" and index + 1 < length and sql[index + 1] == "*":
                    depth += 1
                    index += 2
                elif sql[index] == "*" and index + 1 < length and sql[index + 1] == "/":
                    depth -= 1
                    index += 2
                else:
                    index += 1
            if depth != 0:
                raise SqlValidationError("unterminated block comment")
            continue
        if char == "'":
            index += 1
            closed = False
            while index < length:
                if sql[index] == "\\":
                    index += 2
                    continue
                if sql[index] == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                raise SqlValidationError("unterminated string literal")
            tokens.append("STRING")
            continue
        if char == '"':
            index += 1
            closed = False
            while index < length:
                if sql[index] == '"':
                    if index + 1 < length and sql[index + 1] == '"':
                        index += 2
                        continue
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                raise SqlValidationError("unterminated quoted identifier")
            tokens.append("IDENTIFIER")
            continue
        if char == "$" and DOLLAR_QUOTE_RE.match(sql, index):
            raise SqlValidationError("dollar-quoted strings are not allowed")
        if char == ";":
            tokens.append(";")
            index += 1
            continue
        word = WORD_RE.match(sql, index)
        if word:
            tokens.append(word.group(0).upper())
            index = word.end()
            continue
        number = NUMBER_RE.match(sql, index)
        if number:
            tokens.append("NUMBER")
            index = number.end()
            continue
        tokens.append(char)
        index += 1
    return tokens


def _strip_comments(sql):
    out = []
    length = len(sql)
    index = 0
    while index < length:
        char = sql[index]
        nxt = sql[index + 1] if index + 1 < length else ""
        if char == "-" and nxt == "-":
            newline = sql.find("\n", index + 2)
            if newline == -1:
                break
            out.append("\n")
            index = newline + 1
            continue
        if char == "/" and nxt == "*":
            depth = 1
            index += 2
            while index < length and depth > 0:
                if sql[index] == "/" and index + 1 < length and sql[index + 1] == "*":
                    depth += 1
                    index += 2
                elif sql[index] == "*" and index + 1 < length and sql[index + 1] == "/":
                    depth -= 1
                    index += 2
                else:
                    index += 1
            out.append(" ")
            continue
        if char == "'":
            out.append(char)
            index += 1
            while index < length:
                out.append(sql[index])
                if sql[index] == "\\":
                    index += 1
                    if index < length:
                        out.append(sql[index])
                        index += 1
                    continue
                if sql[index] == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        out.append(sql[index + 1])
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '"':
            out.append(char)
            index += 1
            while index < length:
                out.append(sql[index])
                if sql[index] == '"':
                    if index + 1 < length and sql[index + 1] == '"':
                        out.append(sql[index + 1])
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def validate_single_select(sql):
    tokens = _tokenize(sql)
    if not tokens:
        raise SqlValidationError("SQL is empty")
    semicolons = [idx for idx, token in enumerate(tokens) if token == ";"]
    if semicolons:
        if len(semicolons) > 1:
            raise SqlValidationError("stacked or multiple statements are not allowed")
        if semicolons[0] != len(tokens) - 1:
            raise SqlValidationError("stacked or multiple statements are not allowed")
        tokens = tokens[:-1]
    if not tokens:
        raise SqlValidationError("SQL is empty")
    if tokens[0] not in {"SELECT", "WITH"}:
        raise SqlValidationError("only a single SELECT statement is allowed")
    if "SELECT" not in tokens:
        raise SqlValidationError("only a single SELECT statement is allowed")
    for index, token in enumerate(tokens):
        if token in FORBIDDEN_KEYWORDS:
            raise SqlValidationError(f"forbidden SQL keyword: {token}")
        if token in DANGEROUS_FUNCTIONS:
            raise SqlValidationError(f"forbidden SQL function: {token}")
        if token == "FOR" and index + 1 < len(tokens):
            following = tokens[index + 1]
            if following in {"UPDATE", "SHARE", "KEY", "NO"}:
                raise SqlValidationError("locking clauses are not allowed")
    cleaned = _strip_comments(sql).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    return cleaned


def enforce_row_limit(sql, max_rows, placeholder="%s"):
    if max_rows is None or int(max_rows) <= 0:
        raise SqlValidationError("max_rows must be positive")
    limit = int(max_rows) + 1
    return f"SELECT * FROM ({sql}) AS _agent_query LIMIT {placeholder}", limit


def validate_and_limit(sql, max_rows, placeholder="%s"):
    cleaned = validate_single_select(sql)
    wrapped, limit = enforce_row_limit(cleaned, max_rows, placeholder=placeholder)
    return cleaned, wrapped, limit


validate_select = validate_single_select
validate_single_select_only = validate_single_select
parse_single_select = validate_single_select
