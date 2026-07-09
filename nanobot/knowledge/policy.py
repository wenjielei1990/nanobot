"""Sensitivity classification + confirmation policy for the write path.

Curated predicates carry their own sensitivity; ``classify_sensitivity`` only
runs for *learned* predicates, where a durable but possibly sensitive key/value
(mom_phone, alice_email, a home address) must not slip in as ``normal``.
"""

from __future__ import annotations

import re

from nanobot.knowledge.models import KnowledgeItem

_SECRET = re.compile(
    r"ssn|social.?security|credit.?card|card.?number|cvv|cvc|routing|"
    r"bank.?account|iban|passport|tax.?id|driver.?license|password|passcode|"
    r"api.?key|secret.?key|token|recovery.?code|"
    r"身份证|社会安全|信用卡|银行卡|银行账户|护照|驾照|密码|验证码|密钥|令牌",
    re.IGNORECASE,
)
_PRIVATE = re.compile(
    r"phone|mobile|email|e-mail|address|street|medical|health|doctor|"
    r"birthday|birth.?date|date.?of.?birth|"
    r"电话|手机|邮箱|地址|住址|生日|出生|医生|病历|医疗",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_PHONE = re.compile(r"\+?\d[\d\s().\-]{6,}\d")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CREDIT_CARD = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


def _looks_like_credit_card(text: str) -> bool:
    """Cheap Luhn check to avoid classifying every long number as a card."""
    for match in _CREDIT_CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) < 13 or len(digits) > 19:
            continue
        total = 0
        reverse_digits = digits[::-1]
        for index, char in enumerate(reverse_digits):
            n = int(char)
            if index % 2 == 1:
                n *= 2
                if n > 9:
                    n -= 9
            total += n
        if total % 10 == 0:
            return True
    return False


def classify_sensitivity(predicate: str, value: object) -> str:
    """Deterministic sensitivity for a *learned* item.

    ``private`` means hide/filter by default but write without interrupting the
    user. ``secret`` means write only after explicit confirmation.
    """
    text = str(value)
    combined = f"{predicate} {text}"
    if _SSN.search(text) or _SECRET.search(combined) or _looks_like_credit_card(text):
        return "secret"
    if _EMAIL.search(text) or _PHONE.search(text):
        return "private"
    if _PRIVATE.search(combined):
        return "private"
    return "normal"


def decide(sensitivity: str, prior: KnowledgeItem | None) -> str:
    """Return ``write`` | ``needs_confirmation`` | ``reject``.

    Private knowledge is hidden from default reads/debug views but writes
    directly. Only secret knowledge interrupts the flow for confirmation.
    """
    if sensitivity == "secret":
        return "needs_confirmation"
    return "write"
