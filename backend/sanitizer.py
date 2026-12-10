from __future__ import annotations

import regex
from typing import List, Set, Tuple

# Patterns for client / provenance / patent-filing identifiers that should never leak to AI
# unless the token itself is explicitly the QA hit under review.
SCRUB_PATTERNS: List[Tuple[str, regex.Pattern, str]] = [
    (
        "Patent / Application Numbers",
        regex.compile(
            r"\b(?:PCT/[A-Z]{2}\d{2,4}/\d{4,7}"
            r"|(?:WO|EP|US|CN|JP|KR|DE|FR|GB)\s?\d{2,4}[\s/-]?\d{3,8}(?:\s?[A-Z]\d?)?"
            r"|U\.S\.\s*(?:Pat\.|Provisional|Application)\s*Nos?\.\s*[\d,/ -]+)\b",
            regex.IGNORECASE,
        ),
        "[PAT_REF]",
    ),
    (
        "Email Addresses",
        regex.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[EMAIL]",
    ),
    (
        "URLs / Domains",
        regex.compile(r"\bhttps?://\S+|\bwww\.\S+", regex.IGNORECASE),
        "[URL]",
    ),
    (
        "Company / Applicant Legal Names",
        regex.compile(
            r"\b(?:\p{Lu}[\p{L}\d&.-]+\s+){1,4}(?:Inc\.|LLC|Ltd\.|Limited|Corp\.|Corporation|GmbH|AG|S\.A\.|S\.A\.S\.|S\.r\.l\.|B\.V\.|N\.V\.|Co\.,?\s*Ltd\.|K\.K\.|PLC)\b"
        ),
        "[ORG]",
    ),
    (
        "Client Docket / Matter Codes",
        regex.compile(r"\b(?:Ref\.|Docket|Matter|Case)\s*(?:No\.|#|:)\s*[A-Z0-9._/-]{4,}\b", regex.IGNORECASE),
        "[MATTER_REF]",
    ),
]


def scrub_sensitive_refs(text: str, protected_tokens: Set[str]) -> Tuple[str, List[str]]:
    """
    Redact patent filing IDs, company names, emails, URLs, and matter codes from text
    while avoiding redacting a token that is literally the QA rule hit being judged.
    Returns (scrubbed_text, list_of_redaction_labels_applied).
    """
    applied: List[str] = []
    out = text
    protected_lower = {t.strip().lower() for t in protected_tokens if t.strip()}

    for label, pat, placeholder in SCRUB_PATTERNS:
        changed = False

        def _repl(m: regex.Match) -> str:
            nonlocal changed
            matched = m.group(0)
            m_low = matched.strip().lower()
            # Protect ONLY an exact match of the whole span (never let "AG" unmask "Siemens AG")
            if m_low in protected_lower:
                return matched
            # For legal company names, if the flagged QA token is solely the trailing legal suffix
            # (e.g. "AG" in "Siemens AG"), redact the company name prefix while keeping the suffix visible
            if placeholder == "[ORG]":
                parts = matched.rsplit(None, 1)
                if len(parts) == 2 and parts[1].strip().lower() in protected_lower:
                    changed = True
                    return f"{placeholder} {parts[1]}"
            changed = True
            return placeholder

        out = pat.sub(_repl, out)
        if changed:
            applied.append(label)

    return out, applied


def extract_token_window(text: str, tokens: List[str], max_len: int = 220, radius: int = 75) -> str:
    """
    Keep payload minimal & token-friendly: if a segment is short (<= max_len), return it as-is.
    If long (e.g. a 1,500-char patent claim), extract only a tight local window around the
    flagged token(s) to minimize both client data exposure and LLM input tokens.
    """
    s = text.strip()
    if len(s) <= max_len:
        return s

    spans: List[Tuple[int, int]] = []
    s_low = s.lower()
    for tok in tokens:
        t = tok.strip().lower()
        if not t:
            continue
        idx = s_low.find(t)
        if idx != -1:
            start = max(0, idx - radius)
            end = min(len(s), idx + len(t) + radius)
            spans.append((start, end))

    if not spans:
        return s[:max_len].rstrip() + "…"

    # Merge overlapping spans
    spans.sort()
    merged: List[Tuple[int, int]] = [spans[0]]
    for st, en in spans[1:]:
        prev_st, prev_en = merged[-1]
        if st <= prev_en + 15:
            merged[-1] = (prev_st, max(prev_en, en))
        else:
            merged.append((st, en))

    parts: List[str] = []
    for st, en in merged:
        prefix = "…" if st > 0 else ""
        suffix = "…" if en < len(s) else ""
        parts.append(f"{prefix}{s[st:en].strip()}{suffix}")

    combined = " [...] ".join(parts)
    if len(combined) > max_len + 60:
        combined = combined[: max_len + 60].rstrip() + "…"
    return combined
