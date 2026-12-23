import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests
from pydantic import ValidationError

from agent.schemas import TokenUsage
from safety.masking import redact_text


class LLMError(Exception):
    pass


class LLMConfigError(LLMError):
    pass


class LLMRequestError(LLMError):
    pass


class LLMValidationError(LLMError):
    def __init__(self, message, attempts=None, usage=None, latency_ms=0.0, model=None, errors=None):
        super().__init__(message)
        self.attempts = attempts or []
        self.usage = usage or TokenUsage()
        self.latency_ms = float(latency_ms or 0.0)
        self.model = model
        self.errors = errors or []


@dataclass
class LLMResponse:
    content: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: float = 0.0
    model: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class ValidatedResult:
    value: object
    usage: TokenUsage
    latency_ms: float
    model: str | None
    attempts: int
    content: str
    raw: dict = field(default_factory=dict)
    attempt_log: list = field(default_factory=list)


def estimate_tokens(text):
    return max(1, len(str(text or "")) // 4)


def _usage_from_dict(data):
    data = data or {}
    prompt = int(data.get("prompt_tokens") or data.get("input_tokens") or 0)
    completion = int(data.get("completion_tokens") or data.get("output_tokens") or 0)
    total = int(data.get("total_tokens") or (prompt + completion))
    return TokenUsage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


def _coerce_usage(usage, content):
    if isinstance(usage, TokenUsage):
        return usage
    if isinstance(usage, dict):
        parsed = _usage_from_dict(usage)
        if parsed.total_tokens == 0:
            return TokenUsage(
                completion_tokens=estimate_tokens(content),
                total_tokens=estimate_tokens(content),
            )
        return parsed
    tokens = estimate_tokens(content)
    return TokenUsage(completion_tokens=tokens, total_tokens=tokens)


class OpenAICompatibleClient:
    def __init__(self, settings, post=None):
        self.settings = settings
        self.post = post or requests.post

    def chat(
        self,
        messages,
        model=None,
        temperature=None,
        seed=None,
        max_tokens=None,
        response_format=None,
    ):
        if not self.settings.api_key:
            raise LLMConfigError("LLM_API_KEY is not configured")
        try:
            url = self.settings.chat_completions_url
        except ValueError as exc:
            raise LLMConfigError(str(exc)) from exc
        payload = {
            "model": model or self.settings.model,
            "messages": messages,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "seed": self.settings.seed if seed is None else seed,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
            "stream": False,
            "response_format": response_format or {"type": "json_object"},
        }
        if self.settings.reasoning_effort:
            payload["reasoning_effort"] = self.settings.reasoning_effort
        headers = {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        try:
            response = self.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.settings.request_timeout_seconds,
            )
        except requests.RequestException as exc:
            raise LLMRequestError(f"LLM request failed: {type(exc).__name__}") from exc
        except Exception as exc:
            raise LLMRequestError(f"LLM request failed: {type(exc).__name__}") from exc
        if getattr(response, "status_code", 200) >= 400 and "reasoning_effort" in payload:
            body = ""
            try:
                body = response.text[:500]
            except Exception:
                pass
            lowered = body.lower()
            if getattr(response, "status_code", 200) == 400 and (
                "reasoning_effort" in lowered
                or "unknown field" in lowered
                or "unrecognized" in lowered
            ):
                payload.pop("reasoning_effort", None)
                try:
                    response = self.post(
                        url,
                        headers=headers,
                        json=payload,
                        timeout=self.settings.request_timeout_seconds,
                    )
                except Exception as exc:
                    raise LLMRequestError(f"LLM request failed: {type(exc).__name__}") from exc
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        if getattr(response, "status_code", 200) >= 400:
            body = ""
            try:
                body = response.text[:300]
            except Exception:
                pass
            raise LLMRequestError(
                f"LLM HTTP {response.status_code}: {redact_text(body)}"
            )
        try:
            raw = response.json()
        except Exception as exc:
            raise LLMRequestError("LLM returned non-JSON response") from exc
        try:
            content = raw["choices"][0]["message"]["content"]
        except Exception as exc:
            raise LLMRequestError("LLM response missing choices[0].message.content") from exc
        if isinstance(content, (dict, list)):
            content = json.dumps(content)
        content = str(content or "")
        usage = _usage_from_dict(raw.get("usage"))
        if usage.total_tokens == 0:
            usage = TokenUsage(
                completion_tokens=estimate_tokens(content),
                total_tokens=estimate_tokens(content),
            )
        return LLMResponse(
            content=content,
            usage=usage,
            latency_ms=latency_ms,
            model=raw.get("model") or payload["model"],
            raw=raw,
        )


class ResponseRecorder:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.call_index = 0

    def record(self, state, attempt, response, error=None, call_index=None):
        entry = {
            "call_index": self.call_index if call_index is None else call_index,
            "state": state,
            "attempt": attempt,
            "model": response.model if response else None,
            "content": response.content if response else "",
            "usage": (
                response.usage.model_dump()
                if response and hasattr(response.usage, "model_dump")
                else {}
            ),
            "latency_ms": response.latency_ms if response else 0.0,
            "error": redact_text(str(error))[:1000] if error else None,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry


class ReplayClient:
    def __init__(self, path, model=None):
        self.path = Path(path)
        self.model = model
        self.responses = self._load(self.path)
        self.index = 0

    def _load(self, path):
        text = path.read_text(encoding="utf-8")
        entries = []
        stripped = text.strip()
        if not stripped:
            return entries
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and "responses" in parsed:
                parsed = parsed["responses"]
            if isinstance(parsed, list):
                entries = parsed
            elif isinstance(parsed, dict):
                entries = [parsed]
        except ValueError:
            for line in stripped.splitlines():
                line = line.strip()
                if not line:
                    continue
                entries.append(json.loads(line))
        normalized = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            content = entry.get("content")
            if content is None:
                response = entry.get("response")
                if isinstance(response, str):
                    content = response
                elif isinstance(response, dict):
                    if "content" in response:
                        content = response["content"]
                    elif "choices" in response:
                        try:
                            content = response["choices"][0]["message"]["content"]
                        except Exception:
                            content = ""
            if content is None:
                continue
            if isinstance(content, (dict, list)):
                content = json.dumps(content)
            usage = _coerce_usage(entry.get("usage"), content)
            normalized.append(
                LLMResponse(
                    content=str(content),
                    usage=usage,
                    latency_ms=float(entry.get("latency_ms") or 0.0),
                    model=entry.get("model") or self.model,
                    raw=entry,
                )
            )
        return normalized

    def chat(self, messages, **kwargs):
        if self.index >= len(self.responses):
            raise LLMRequestError("replay responses exhausted")
        response = self.responses[self.index]
        self.index += 1
        return response


def _extract_json(content):
    text = str(content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(text[index:])
                return value
            except ValueError:
                continue
    raise ValueError("response is not valid JSON")


class ValidatingLLM:
    def __init__(self, client, settings, recorder=None, on_attempt=None):
        self.client = client
        self.settings = settings
        self.recorder = recorder
        self.on_attempt = on_attempt

    def generate(
        self,
        state,
        messages,
        schema,
        extra_validator=None,
        call_index=0,
        max_tokens=None,
    ):
        max_attempts = 1 + max(0, int(self.settings.max_retries))
        call_max_tokens = (
            self.settings.max_tokens if max_tokens is None else int(max_tokens)
        )
        total_usage = TokenUsage()
        total_latency = 0.0
        attempt_log = []
        errors = []
        model_name = self.settings.model
        current_messages = list(messages)
        last_content = ""
        for attempt in range(max_attempts):
            response = None
            attempt_error = None
            try:
                kwargs = {
                    "model": self.settings.model,
                    "temperature": self.settings.temperature,
                    "seed": self.settings.seed,
                    "max_tokens": call_max_tokens,
                }
                if hasattr(self.client, "chat"):
                    response = self.client.chat(current_messages, **kwargs)
                elif callable(self.client):
                    response = self.client(current_messages, **kwargs)
                else:
                    raise LLMRequestError("LLM client has no chat method")
                if not isinstance(response, LLMResponse):
                    response = self._coerce_response(response)
                last_content = response.content
                model_name = response.model or model_name
                total_usage = total_usage + response.usage
                total_latency += float(response.latency_ms or 0.0)
                if self.recorder is not None:
                    self.recorder.record(
                        state, attempt, response, call_index=call_index
                    )
                try:
                    data = _extract_json(response.content)
                    value = schema.model_validate(data)
                    if extra_validator is not None:
                        extra_validator(value)
                except (ValueError, ValidationError) as exc:
                    attempt_error = redact_text(str(exc))[:1500]
                else:
                    log_item = {
                        "attempt": attempt + 1,
                        "ok": True,
                        "usage": response.usage,
                        "latency_ms": response.latency_ms,
                        "model": model_name,
                        "error": None,
                    }
                    attempt_log.append(log_item)
                    if self.on_attempt is not None:
                        self.on_attempt(state, log_item)
                    return ValidatedResult(
                        value=value,
                        usage=total_usage,
                        latency_ms=round(total_latency, 3),
                        model=model_name,
                        attempts=attempt + 1,
                        content=response.content,
                        raw=response.raw,
                        attempt_log=attempt_log,
                    )
            except Exception as exc:
                attempt_error = redact_text(f"{type(exc).__name__}: {exc}")[:1500]
                if response is None:
                    if self.recorder is not None:
                        self.recorder.record(
                            state, attempt, None, error=attempt_error, call_index=call_index
                        )
            log_item = {
                "attempt": attempt + 1,
                "ok": False,
                "usage": response.usage if response else TokenUsage(),
                "latency_ms": response.latency_ms if response else 0.0,
                "model": model_name,
                "error": attempt_error,
            }
            attempt_log.append(log_item)
            errors.append(attempt_error or "unknown validation error")
            if self.on_attempt is not None:
                self.on_attempt(state, log_item)
            if attempt < max_attempts - 1:
                current_messages = list(messages)
                if last_content:
                    current_messages.append({"role": "assistant", "content": last_content})
                current_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous response failed validation: "
                            f"{attempt_error}. Return only a corrected JSON object matching the required schema."
                        ),
                    }
                )
        raise LLMValidationError(
            f"model output failed validation after {max_attempts} attempts",
            attempts=attempt_log,
            usage=total_usage,
            latency_ms=round(total_latency, 3),
            model=model_name,
            errors=errors,
        )

    def _coerce_response(self, response):
        if isinstance(response, LLMResponse):
            return response
        if isinstance(response, dict):
            content = response.get("content")
            if content is None and "choices" in response:
                try:
                    content = response["choices"][0]["message"]["content"]
                except Exception:
                    content = ""
            if isinstance(content, (dict, list)):
                content = json.dumps(content)
            return LLMResponse(
                content=str(content or ""),
                usage=_coerce_usage(response.get("usage"), content),
                latency_ms=float(response.get("latency_ms") or 0.0),
                model=response.get("model"),
                raw=response,
            )
        content = getattr(response, "content", response)
        if isinstance(content, (dict, list)):
            content = json.dumps(content)
        usage = getattr(response, "usage", None)
        return LLMResponse(
            content=str(content or ""),
            usage=_coerce_usage(usage, content),
            latency_ms=float(getattr(response, "latency_ms", 0.0) or 0.0),
            model=getattr(response, "model", None),
            raw=getattr(response, "raw", {}),
        )
