import copy
import inspect
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from src.schemas import EvidenceItem

_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "account_id",
        "external_id",
        "api_key",
        "token",
        "secret",
        "tax_id",
        "telegram_user_id",
        "password",
        "passwd",
        "access_token",
        "refresh_token",
        "webhook_secret",
        "client_secret",
        "private_key",
        "authorization",
        "ssn",
        "npwp",
        "nik",
    }
)

_SENSITIVE_SUFFIXES = (
    "_account_id",
    "_external_id",
    "_api_key",
    "_token",
    "_secret",
    "_tax_id",
    "_telegram_user_id",
    "_password",
    "_private_key",
)


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(float(self.timeout_seconds))
            or float(self.timeout_seconds) <= 0.0
        ):
            raise ValueError("timeout_seconds must be a finite positive number")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LLMConfig":
        source = os.environ if env is None else env
        provider = str(source.get("LLM_PROVIDER", "")).strip()
        model = str(source.get("LLM_MODEL", "")).strip()
        raw_api_key = source.get("LLM_API_KEY", "")
        api_key = str(raw_api_key).strip() or None if raw_api_key is not None else None

        raw_timeout = str(source.get("LLM_TIMEOUT_SECONDS", "")).strip()
        if raw_timeout:
            try:
                timeout_seconds = float(raw_timeout)
            except ValueError as exc:
                raise ValueError(
                    f"LLM_TIMEOUT_SECONDS must be a finite positive number, got {raw_timeout!r}"
                ) from exc
        else:
            timeout_seconds = 30.0

        return cls(
            provider=provider,
            model=model,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
        )


@runtime_checkable
class LLMClient(Protocol):
    def generate_structured(
        self,
        *,
        role: str,
        system_prompt: str,
        user_payload: dict[str, object],
        schema_name: str,
    ) -> dict[str, object]: ...


def _is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    return any(lowered.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES)


def _redact_value(value: object) -> object:
    if isinstance(value, dict):
        redacted: dict[object, object] = {}
        for k, v in value.items():
            if _is_sensitive_key(k):
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = _redact_value(v)
        return redacted
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_value(item) for item in value]
    return value


def redact_for_llm(payload: dict[str, object]) -> dict[str, object]:
    """Return a fresh copy of payload with sensitive keys masked before LLM prompt dispatch."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    result = _redact_value(payload)
    assert isinstance(result, dict)
    return result


def _invoke_mock_callable(
    fn: Callable[..., object],
    *,
    role: str,
    system_prompt: str,
    user_payload: dict[str, object],
    schema_name: str,
) -> object:
    sig = inspect.signature(fn)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if has_var_kw:
        return fn(
            role=role,
            system_prompt=system_prompt,
            user_payload=user_payload,
            schema_name=schema_name,
        )
    kw_names = {
        name
        for name, p in params.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    if kw_names.intersection({"role", "system_prompt", "user_payload", "schema_name"}):
        kwargs: dict[str, object] = {}
        if "role" in kw_names:
            kwargs["role"] = role
        if "system_prompt" in kw_names:
            kwargs["system_prompt"] = system_prompt
        if "user_payload" in kw_names:
            kwargs["user_payload"] = user_payload
        if "schema_name" in kw_names:
            kwargs["schema_name"] = schema_name
        return fn(**kwargs)
    positional = [
        p
        for p in params.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) == 0:
        return fn()
    if len(positional) == 1:
        return fn(user_payload)
    return fn(role, system_prompt, user_payload, schema_name)


class MockLLMClient:
    """Deterministic offline LLM client supporting static mappings, revision keys, callables, and fault injection."""

    def __init__(
        self,
        responses: Mapping[str | tuple[str, int], object] | Callable[..., object] | None = None,
    ) -> None:
        if callable(responses):
            self._handler: Callable[..., object] | None = responses
            self._responses: dict[str | tuple[str, int], object] = {}
        elif responses is None:
            self._handler = None
            self._responses = {}
        elif isinstance(responses, Mapping):
            self._handler = None
            self._responses = dict(responses)
        else:
            raise TypeError("responses must be a mapping, callable, or None")
        self._call_counts: dict[str, int] = {}
        self.calls: list[dict[str, object]] = []

    def generate_structured(
        self,
        *,
        role: str,
        system_prompt: str,
        user_payload: dict[str, object],
        schema_name: str,
    ) -> dict[str, object]:
        payload_copy = redact_for_llm(user_payload) if isinstance(user_payload, dict) else {}
        if (
            isinstance(user_payload, dict)
            and "revision_count" in user_payload
            and type(user_payload["revision_count"]) is int
        ):
            rev = user_payload["revision_count"]
        else:
            rev = self._call_counts.get(role, 0)

        self._call_counts[role] = self._call_counts.get(role, 0) + 1
        self.calls.append(
            {
                "role": role,
                "schema_name": schema_name,
                "revision_count": rev,
            }
        )

        if self._handler is not None:
            outcome = _invoke_mock_callable(
                self._handler,
                role=role,
                system_prompt=system_prompt,
                user_payload=payload_copy,
                schema_name=schema_name,
            )
        elif (role, rev) in self._responses:
            outcome = self._responses[(role, rev)]
        elif role in self._responses:
            outcome = self._responses[role]
        else:
            raise RuntimeError(
                f"No mock LLM response configured for role={role!r}, revision={rev}"
            )

        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, type) and issubclass(outcome, BaseException):
            raise outcome(f"Injected mock LLM failure for role={role!r}")
        if callable(outcome):
            outcome = _invoke_mock_callable(
                outcome,
                role=role,
                system_prompt=system_prompt,
                user_payload=payload_copy,
                schema_name=schema_name,
            )
            if isinstance(outcome, BaseException):
                raise outcome

        if isinstance(outcome, dict):
            return copy.deepcopy(outcome)
        # Allow returning malformed non-dict payloads intact when testing fail-safe parsing.
        return outcome  # type: ignore[return-value]


def build_llm_client(
    config: LLMConfig,
    *,
    mock_responses: Mapping[str | tuple[str, int], object] | None = None,
    mock_handler: Callable[..., object] | None = None,
    live_adapter: Callable[[LLMConfig], LLMClient] | None = None,
) -> LLMClient:
    """Build an offline MockLLMClient or delegate to an explicit live provider adapter."""
    if not isinstance(config, LLMConfig):
        raise TypeError("config must be an LLMConfig")

    provider = config.provider.strip().lower()
    if provider == "mock":
        if mock_handler is not None:
            return MockLLMClient(mock_handler)
        return MockLLMClient(mock_responses or {})

    if provider == "":
        if mock_handler is not None:
            return MockLLMClient(mock_handler)
        if mock_responses is not None:
            return MockLLMClient(mock_responses)
        raise RuntimeError(
            "LLM_PROVIDER is unset and no mock responses or live adapter were provided"
        )

    if not config.model.strip():
        raise RuntimeError(f"LLM_MODEL is required for provider {config.provider!r}")

    if provider not in {"ollama", "local"} and not config.api_key:
        raise RuntimeError(f"LLM_API_KEY is missing for live provider {config.provider!r}")

    if live_adapter is None:
        raise RuntimeError(
            f"Live LLM provider {config.provider!r} has no configured adapter in Phase 1"
        )

    return live_adapter(config)


def index_valid_evidence(
    evidence: object,
) -> tuple[dict[str, EvidenceItem], list[dict[str, object]]]:
    """Partition evidence into valid 'ok' items keyed by evidence_id and rejected/partial issue records."""
    valid: dict[str, EvidenceItem] = {}
    issues: list[dict[str, object]] = []

    if not isinstance(evidence, list):
        issues.append({"source_id": "", "evidence_id": "", "status": "failed", "reason": "evidence must be a list"})
        return valid, issues

    for idx, item in enumerate(evidence):
        if not isinstance(item, dict):
            issues.append(
                {
                    "index": idx,
                    "source_id": "",
                    "evidence_id": "",
                    "status": "failed",
                    "reason": "evidence item must be a dict",
                }
            )
            continue

        ev_id = str(item.get("evidence_id", "")).strip()
        src_id = str(item.get("source_id", "")).strip()
        status = item.get("status")
        url = item.get("url")
        published_at = item.get("published_at")

        if status != "ok":
            issues.append(
                {
                    "index": idx,
                    "source_id": src_id,
                    "evidence_id": ev_id,
                    "status": status,
                    "reason": f"evidence status is {status!r}",
                }
            )
            continue

        if not ev_id or not isinstance(url, str) or not url.strip() or not isinstance(published_at, str) or not published_at.strip():
            issues.append(
                {
                    "index": idx,
                    "source_id": src_id,
                    "evidence_id": ev_id,
                    "status": "failed",
                    "reason": "ok evidence item missing required evidence_id, url, or published_at",
                }
            )
            continue

        if ev_id in valid:
            issues.append(
                {
                    "index": idx,
                    "source_id": src_id,
                    "evidence_id": ev_id,
                    "status": "failed",
                    "reason": f"duplicate evidence_id {ev_id!r}",
                }
            )
            continue

        valid[ev_id] = item  # type: ignore[assignment]

    return valid, issues


def validate_citations(
    citations: object,
    valid_evidence_by_id: Mapping[str, EvidenceItem],
) -> tuple[bool, list[str]]:
    """Verify citations link to existing 'ok' evidence items with non-empty published_at and exact URL match."""
    if not isinstance(citations, list):
        return False, ["citations must be a list"]

    errors: list[str] = []
    for idx, citation in enumerate(citations):
        if not isinstance(citation, dict):
            errors.append(f"citation[{idx}] must be a dict")
            continue

        ev_id = citation.get("evidence_id")
        if not isinstance(ev_id, str) or not ev_id.strip():
            errors.append(f"citation[{idx}] missing non-empty evidence_id")
            continue
        ev_key = ev_id.strip()

        ev_item = valid_evidence_by_id.get(ev_key)
        if ev_item is None or not isinstance(ev_item, dict):
            errors.append(f"citation[{idx}] references unknown evidence_id {ev_key!r}")
            continue

        if ev_item.get("status") != "ok":
            errors.append(
                f"citation[{idx}] references non-ok evidence_id {ev_key!r} (status={ev_item.get('status')!r})"
            )

        cit_pub = citation.get("published_at")
        ev_pub = ev_item.get("published_at")
        if not isinstance(cit_pub, str) or not cit_pub.strip():
            errors.append(f"citation[{idx}] missing non-empty published_at")
        if not isinstance(ev_pub, str) or not ev_pub.strip():
            errors.append(f"citation[{idx}] evidence {ev_key!r} missing non-empty published_at")

        cit_url = citation.get("url")
        ev_url = ev_item.get("url")
        if not isinstance(cit_url, str) or not cit_url.strip():
            errors.append(f"citation[{idx}] missing non-empty url")
        elif not isinstance(ev_url, str) or not ev_url.strip():
            errors.append(f"citation[{idx}] evidence {ev_key!r} missing non-empty url")
        elif cit_url != ev_url:
            errors.append(
                f"citation[{idx}] url mismatch for {ev_key!r}: {cit_url!r} != {ev_url!r}"
            )

        claim = citation.get("claim")
        if not isinstance(claim, str) or not claim.strip():
            errors.append(f"citation[{idx}] missing non-empty claim")

    return len(errors) == 0, errors
