"""PII redaction for logs, traces and long-term memory.

Rubric: *PII Redaction*. Two interchangeable redactors:
  * `RegexPiiRedactor` – offline, deterministic, tuned for Polish identifiers
    (PESEL with checksum validation, ID card, passport, IBAN, phone, e-mail,
    street addresses, precise GPS coordinates).
  * `CloudDlpPiiRedactor` – Google Cloud Sensitive Data Protection (DLP)
    `deidentify_content`, enabled with `ENABLE_CLOUD_DLP=true`; falls back to
    the regex redactor on any error so logging never breaks.
"""

from __future__ import annotations

import functools
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

_PESEL_WEIGHTS = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)


def is_valid_pesel(candidate: str) -> bool:
    """Validates a PESEL number using the official checksum algorithm."""
    if not re.fullmatch(r"\d{11}", candidate):
        return False
    total = sum(int(d) * w for d, w in zip(candidate[:10], _PESEL_WEIGHTS, strict=True))
    return (10 - total % 10) % 10 == int(candidate[10])


@dataclass
class RedactionResult:
    text: str
    findings: dict[str, int] = field(default_factory=dict)

    @property
    def redacted(self) -> bool:
        return bool(self.findings)


class PiiRedactor(Protocol):
    def redact(self, text: str) -> RedactionResult: ...


class RegexPiiRedactor:
    """Deterministic redactor for Polish PII."""

    _PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
        ("IBAN", re.compile(r"\bPL\s?\d{2}(?:\s?\d{4}){6}\b", re.IGNORECASE)),
        ("CARD_NUMBER", re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")),
        ("ID_CARD", re.compile(r"\b[A-Z]{3}\s?\d{6}\b")),
        ("PASSPORT", re.compile(r"\b[A-Z]{2}\s?\d{7}\b")),
        ("PHONE", re.compile(r"(?<!\d)(?:\+48[\s-]?)?(?:\d{3}[\s-]?\d{3}[\s-]?\d{3}|\d{2}[\s-]\d{3}[\s-]\d{2}[\s-]\d{2})(?!\d)")),
        ("STREET_ADDRESS", re.compile(
            r"\b(?:ul\.|ulica|al\.|aleja|os\.|osiedle|pl\.)\s+[A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż.\- ]{1,40}?\s\d{1,4}[a-zA-Z]?(?:/\d{1,4})?\b"
        )),
    )
    _COORDS = re.compile(r"(?<![\d.])(-?\d{1,2}\.\d{3,})\s*,\s*(-?\d{1,3}\.\d{3,})(?![\d.])")
    _ELEVEN_DIGITS = re.compile(r"(?<!\d)\d{11}(?!\d)")

    def redact(self, text: str, include: frozenset[str] | None = None) -> RedactionResult:
        """Redacts PII. `include` limits redaction to the given finding types."""
        if not text:
            return RedactionResult(text=text or "")
        findings: Counter[str] = Counter()

        def wanted(label: str) -> bool:
            return include is None or label in include

        def _pesel(match: re.Match[str]) -> str:
            if is_valid_pesel(match.group(0)):
                findings["PESEL"] += 1
                return "[PESEL]"
            return match.group(0)

        out = self._ELEVEN_DIGITS.sub(_pesel, text) if wanted("PESEL") else text
        for label, pattern in self._PATTERNS:
            if not wanted(label):
                continue
            out, n = pattern.subn(f"[{label}]", out)
            if n:
                findings[label] += n

        def _coarsen(match: re.Match[str]) -> str:
            findings["PRECISE_COORDINATES"] += 1
            return f"{float(match.group(1)):.2f},{float(match.group(2)):.2f}"

        if wanted("PRECISE_COORDINATES"):
            out = self._COORDS.sub(_coarsen, out)
        return RedactionResult(text=out, findings=dict(findings))


# Identifiers that must never be persisted in session history, even when typed
# by the user. Phones are intentionally excluded so the (human-approved) family
# notification tool can still receive a contact number.
STORAGE_SENSITIVE_TYPES = frozenset({"PESEL", "ID_CARD", "PASSPORT", "IBAN", "CARD_NUMBER"})


class CloudDlpPiiRedactor:  # pragma: no cover - requires Google Cloud
    """Redacts with Google Cloud Sensitive Data Protection (DLP)."""

    _INFO_TYPES = (
        "POLAND_PESEL_NUMBER", "POLAND_NATIONAL_ID_NUMBER", "POLAND_PASSPORT", "PHONE_NUMBER",
        "EMAIL_ADDRESS", "IBAN_CODE", "CREDIT_CARD_NUMBER", "STREET_ADDRESS", "PERSON_NAME",
    )

    def __init__(self, project: str, fallback: PiiRedactor | None = None):
        from google.cloud import dlp_v2

        self._client = dlp_v2.DlpServiceClient()
        self._parent = f"projects/{project}/locations/global"
        self._fallback = fallback or RegexPiiRedactor()

    def redact(self, text: str) -> RedactionResult:
        if not text:
            return RedactionResult(text=text or "")
        try:
            response = self._client.deidentify_content(
                request={
                    "parent": self._parent,
                    "inspect_config": {"info_types": [{"name": n} for n in self._INFO_TYPES]},
                    "deidentify_config": {
                        "info_type_transformations": {
                            "transformations": [{"primitive_transformation": {"replace_with_info_type_config": {}}}]
                        }
                    },
                    "item": {"value": text},
                }
            )
            out = response.item.value
            findings = Counter(
                t.info_type.name for t in response.overview.transformation_summaries for _ in range(1)
            )
            # Regex pass afterwards catches coordinates that DLP does not cover.
            regex = self._fallback.redact(out)
            findings.update(regex.findings)
            return RedactionResult(text=regex.text, findings=dict(findings))
        except Exception as exc:
            logger.warning("pii.dlp_fallback", extra={"error_type": type(exc).__name__})
            return self._fallback.redact(text)


@functools.lru_cache(maxsize=1)
def get_redactor() -> PiiRedactor:
    """Returns the configured redactor (Cloud DLP if enabled, else regex)."""
    from ..config import get_settings

    settings = get_settings()
    if settings.enable_cloud_dlp and settings.google_cloud_project:
        try:
            return CloudDlpPiiRedactor(settings.google_cloud_project)
        except Exception as exc:  # pragma: no cover
            logger.warning("pii.dlp_unavailable", extra={"error_type": type(exc).__name__})
    return RegexPiiRedactor()


def redact_text(text: str) -> str:
    return get_redactor().redact(text).text


def redact_obj(obj: Any, _depth: int = 0) -> Any:
    """Recursively redacts strings inside dicts/lists (for structured logs)."""
    if _depth > 6:
        return obj
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, _depth + 1) for v in obj]
    return obj
