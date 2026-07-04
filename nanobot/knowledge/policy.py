"""Sensitivity classification + confirmation policy for the write path.

Curated predicates carry their own sensitivity; ``classify_sensitivity`` only
runs for *learned* predicates, where a durable but possibly sensitive key/value
(mom_phone, alice_email, a home address) must not slip in as ``normal``.
"""

from __future__ import annotations

import re

from nanobot.knowledge.models import Fact

_SENSITIVE = re.compile(
    r"phone|mobile|email|e-mail|address|street|ssn|social.?security|passport|"
    r"credit.?card|payment|bank|iban|account|medical|health|password|"
    r"电话|手机|邮箱|地址|住址|身份证|护照|银行|密码|账号|账户|病历|医疗",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_PHONE = re.compile(r"\+?\d[\d\s().\-]{6,}\d")


def classify_sensitivity(predicate: str, value: object) -> str:
    """Deterministic sensitivity for a *learned* fact — bias toward private.

    False positives (over-tagging) just cost an extra confirmation; false
    negatives leak sensitive data as ``normal``, so err private.
    """
    text = str(value)
    if _EMAIL.search(text) or _PHONE.search(text):
        return "private"
    if _SENSITIVE.search(f"{predicate} {text}"):
        return "private"
    return "normal"


def decide(sensitivity: str, prior: Fact | None) -> str:
    """Return ``write`` | ``needs_confirmation`` | ``reject``.

    V1: private/secret always confirm; low-sensitivity explicit statements write
    directly (including overriding a prior value — the user just said so).
    """
    if sensitivity in ("private", "secret"):
        return "needs_confirmation"
    return "write"
