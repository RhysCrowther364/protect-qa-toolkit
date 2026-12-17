from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict, List, Optional, Set, Tuple
import regex  # Full Unicode regex engine (\p{L}, \p{Lu}, \p{Ll}, \p{N})

from .models import (
    CategorySummary,
    GovernanceSummary,
    JobType,
    QAIssue,
    Segment,
    TermEntry,
)
from .locale_rules import (
    check_cjk_checklist_rules,
    has_eu_acronym_equivalent,
    is_cjk_lang,
    is_cjk_ordinal_matched,
    is_cjk_small_number_spelled,
    is_ordinal_matched,
    is_small_number_spelled_in_text,
    normalize_fullwidth,
    normalize_number_safe,
    normalize_super_sub,
    range_present_in_target,
    resolve_rule_profile,
    symbol_present_in_target,
    uses_eu_decimal_comma,
)
from .pass2_service import build_pass2_plan, is_enterprise_ai_configured
from .rte_knowledge import has_rte_equivalent

# ---------------------------------------------------------------------------
# Category Definitions (clean labels without '@' markers)
# ---------------------------------------------------------------------------
CATEGORY_META: Dict[str, Dict] = {
    "basic": {
        "label": "Basic (Untranslated & Inconsistency)",
        "sheet_name": "Basic",
        "description": "Untranslated segments, target inconsistencies (same source, different target), and source inconsistencies.",
        "pass2_capable": False,
    },
    "term_verify": {
        "label": "Terminology Verification",
        "sheet_name": "Terminology",
        "description": "Checks source vs. target occurrence counts against an uploaded Term List (supports literal & regex).",
        "pass2_capable": False,
    },
    "all_caps": {
        "label": "ALL CAPS / Acronyms",
        "sheet_name": "ALL CAPS",
        "description": "Unicode uppercase tokens (including accented European capitals like É, Ü, Ö, Ç) missing or altered in target.",
        "pass2_capable": True,
    },
    "abbreviations": {
        "label": "Abbreviations (Patent & European)",
        "sheet_name": "Abbreviations",
        "description": "Dotted & patent abbreviations (Fig., e.g., i.e., No., et al., wt.%, z.B., c.-à-d., n°) with European & RTE equivalence awareness.",
        "pass2_capable": True,
    },
    "camel_case": {
        "label": "CamelCase / PascalCase",
        "sheet_name": "CamelCase",
        "description": "Mixed-case technical/chemical/brand identifiers (e.g., mRNA, iPhone, BioTech, NaCl) across Unicode scripts.",
        "pass2_capable": True,
    },
    "numeric": {
        "label": "Numeric Values (Locale-Aware)",
        "sheet_name": "Numeric",
        "description": "Compares numbers while normalizing European decimals/thousands (1,000.50 ↔ 1.000,50 / 1 000,50).",
        "pass2_capable": True,
    },
    "alphanum": {
        "label": "Alphanumeric Codes & Ref. Numerals",
        "sheet_name": "Alphanumeric",
        "description": "Patent reference numerals & IPC/chemical codes (e.g., 10a, 102b, C12N, WO2024, A61K).",
        "pass2_capable": True,
    },
    "num_symbol": {
        "label": "Numeric Symbols & Ranges",
        "sheet_name": "Numeric Symbols",
        "description": "Ranges, ratios, percentages, and European spacing (10–20, 1:5, 50% ↔ 50 %).",
        "pass2_capable": True,
    },
    "symbol": {
        "label": "Symbols & Units",
        "sheet_name": "Symbols",
        "description": "Math, temperature, IP, and Greek symbols (≥, ≤, ±, ×, ÷, °C, °F, ®, ©, ™, §, µ, α, β, €).",
        "pass2_capable": True,
    },
    "checklist": {
        "label": "Checklist (Brackets, Quotes & Punctuation)",
        "sheet_name": "Checklist",
        "description": "Nested brackets/European quotes («», „“, (), [], {}, ¿?, ¡!), length ratio, duplicate/mixed punctuation, extra spaces.",
        "pass2_capable": False,
    },
    "custom": {
        "label": "Custom Pattern Search",
        "sheet_name": "Custom",
        "description": "Ad-hoc source/target text or regex pattern check.",
        "pass2_capable": False,
    },
}

CJK_LANG_PREFIXES = ("ja", "zh", "ko")

# ---------------------------------------------------------------------------
# Built-in Patent & European Abbreviation Equivalence Groups
# ---------------------------------------------------------------------------
ABBREV_EQUIV_GROUPS: List[Set[str]] = [
    {
        "e.g.", "eg.", "z.b.", "z. b.", "zum beispiel",
        "p.ex.", "p. ex.", "par exemple",
        "p.ej.", "p. ej.", "v.g.", "por ejemplo",
        "es.", "p.es.", "per esempio", "ad esempio",
        "por exemplo", "np.", "na przykład",
        "bijv.", "bijvoorbeeld", "t.ex.", "till exempel",
    },
    {
        "i.e.", "ie.", "d.h.", "d. h.", "das heißt", "das heisst",
        "c.-à-d.", "c.à.d.", "c-à-d", "c'est-à-dire",
        "es decir", "o sea", "cioè", "vale a dire",
        "isto é", "ou seja", "tzn.", "to jest",
        "d.w.z.", "dat wil zeggen", "d.v.s.",
    },
    {"fig.", "figs.", "abb.", "figg.", "afb.", "rys.", "kuva", "figura", "figure", "abbildung"},
    {"no.", "nos.", "nr.", "n°", "nº", "n.°", "n.º", "n.", "núm.", "nr", "nummer", "numéro", "número"},
    {"etc.", "usw.", "und so weiter", "ecc.", "eccetera", "itd.", "enz.", "enzovoort", "osv.", "et cetera"},
    {"approx.", "ca.", "env.", "aprox.", "circa", "ok.", "ungefähr"},
    {"et al.", "u.a.", "u. a.", "et coll.", "y col.", "m.fl."},
    {"vs.", "v.", "gegen", "contra", "contre"},
    {"cf.", "vgl.", "cfr.", "por."},
    {"ref.", "réf.", "bez.", "rif."},
    {"vol.", "bd.", "t.", "tomo"},
    {"wt.%", "wt%", "gew.-%", "gew.%", "% en poids", "% en peso", "% in peso"},
    {"mol%", "mol.%", "mol-%", "% mol", "% en moles"},
    {"vol.%", "vol%", "vol.-%", "% en vol.", "% vol"},
    {"resp.", "bzw.", "respect.", "risp.", "odp."},
    {"min.", "mind.", "mín."},
    {"max.", "maks.", "máx."},
    {"hr", "hr.", "hrs", "hrs.", "std.", "h"},
    {"sec", "sec.", "sek.", "s"},
    {"rpm", "r.p.m.", "u/min", "tr/min", "giri/min"},
]

# Pre-compile regexes (full Unicode!)
RE_HAS_LETTER = regex.compile(r"\p{L}")
RE_MULTI_WS = regex.compile(r"\s+")
RE_TRAILING_PUNCT = regex.compile(r"[;；:：,，.。、]+$")

# Unicode-aware CamelCase / PascalCase
RE_CAMEL = regex.compile(
    r"(?<!\p{L})(?:"
    r"\p{Lu}{2,}\p{Ll}+"              # e.g. NaCl, DNAse, HTTPServer
    r"|\p{Ll}+\p{Lu}\p{L}*"           # e.g. mRNA, iPhone, pH, dNTP
    r"|\p{Lu}\p{Ll}+\p{Lu}\p{L}*"     # e.g. BioTech, PolyEthylene, ÜberMensch
    r")(?!\p{L})"
)

# Dotted / patent / European abbreviations
# Split into case-insensitive shorthand (e.g., i.e., wt.%, etc.) and case-sensitive title/noun abbreviations
# (so sentence-ending lowercase 'prior art.' does NOT falsely match 'Art.'!)
RE_ABBREV_CI = regex.compile(
    r"(?<!\p{L})(?:"
    r"c\.-?à-?d\.?"
    r"|e\.g\.|i\.e\.|z\.\s?B\.|d\.\s?h\.|u\.\s?a\.|p\.\s?ex\.|p\.\s?ej\.|v\.g\.|et\s+al\."
    r"|wt\.?%|vol\.?%|mol\.?%|Gew\.-?%"
    r"|n[°º]|N\.[°º]"
    r"|(?:figs?|abb|nr|nos?|ref|réf|approx|ca|etc|usw|bzw|vgl|cf|vs|min|max|resp|esp|incl|excl|std|avg|eq)\."
    r"|\p{L}\.(?:\p{L}\.)+"
    r")(?!\p{L})",
    regex.IGNORECASE,
)

RE_ABBREV_CS = regex.compile(
    r"(?<!\p{L})(?:Art|Abs|Par|Sec|Ch|Tab|Ex|Comp|Vol|Bd)\.(?!\p{L})"
)

# Parenthesized technical abbreviations (e.g., (CTB), (VAD), (lsnr), (CMOS), (GDR), (AID))
RE_PAREN_ABBREV = regex.compile(r"\(([A-Za-z][A-Za-z0-9_-]{1,7})\)")

# Standard patent & technical standard identifiers whose dots MUST NOT become decimal commas
# e.g. EP 24 171 806.3, G.720.1, H.264, H.265, IEEE 802.11, ISO 9001.2
RE_STANDARD_ID = regex.compile(
    r"\b(?:EP\s*\d{2}\s*\d{3}\s*\d{3}\.\d"
    r"|[A-Z]\.\d{2,4}(?:\.\d+)*"
    r"|(?:IEEE|ISO|IEC|ITU-T|3GPP\s+TS)\s*\d+(?:\.\d+)+)\b"
)

# Common English dictionary words that can appear in parentheses (never flag as abbreviations)
COMMON_PAREN_WORDS: Set[str] = {
    "or", "and", "the", "for", "with", "from", "that", "this", "each", "both", "one", "two",
    "all", "any", "not", "but", "see", "use", "used", "also", "such", "more", "less", "only",
    "high", "low", "left", "right", "top", "end", "new", "old", "big", "small", "first", "last",
    "here", "note", "step", "part", "type", "form", "mode", "case", "time", "data", "code",
    "unit", "set", "bit", "bits", "byte", "line", "page", "text", "word", "name", "list",
    "fig", "figs", "ref", "no", "nos", "etc", "max", "min", "avg", "std", "yes", "non",
}

# Standard ALL-CAPS patent section heading words (skip when entire segment is an ALL-CAPS heading)
PATENT_HEADING_WORDS: Set[str] = {
    "DESCRIPTION", "CLAIMS", "CLAIM", "DRAWING", "DRAWINGS", "ABSTRACT", "AMENDED",
    "FIELD", "BACKGROUND", "SUMMARY", "BRIEF", "DETAILED", "INVENTION", "FIGURES",
    "EMBODIMENTS", "METHOD", "APPARATUS", "SYSTEM", "DEVICE", "PROCESS", "TECHNICAL",
    "PRIOR", "ART", "OBJECT", "ADVANTAGES", "EXAMPLES", "EXAMPLE", "TABLE", "TABLES",
    "OF", "THE", "AND", "FOR", "IN", "TO", "ON", "AN", "BY", "WITH", "FROM", "AS", "AT",
}

# Locale-aware number pattern (captures decimals, leading-zero decimals like .5, & thousands separators)
# European version uses (?<!\p{L}) to avoid matching digits inside European alphanumeric codes (e.g. C12N).
# CJK version uses (?<![A-Za-z]) because CJK characters (e.g. 含有100.5毫克) are \p{L} with no spaces!
RE_NUMBER = regex.compile(
    r"(?<!\p{L})(?<!\d)(?:"
    r"\d{1,3}(?:[.,\u00a0'\u202f]\d{3})+(?:[.,]\d+)?"
    r"|\d+[.,]\d+"
    r"|(?<![\d.])\.\d+"
    r"|\d+"
    r")"
)
RE_NUMBER_CJK = regex.compile(
    r"(?<![A-Za-z\d])(?:"
    r"\d{1,3}(?:[.,\u00a0'\u202f]\d{3})+(?:[.,]\d+)?"
    r"|\d+[.,]\d+"
    r"|(?<![\d.])\.\d+"
    r"|\d+"
    r")(?!\d)"
)

# Alphanumeric patent codes & reference numerals (e.g., 10a, 102b, C12N, WO2024, A61K, S1)
RE_ALPHANUM = regex.compile(
    r"(?<!\p{L})(?<!\d)(?:"
    r"\d+\p{L}+"
    r"|\p{L}+\d+\p{L}*"
    r")(?!\p{L})(?!\d)"
)
# Units that may legitimately be written with or without a space after the number (case-sensitive)
_SPACEABLE_UNITS = {
    "V", "mV", "kV", "A", "mA", "W", "kW", "Hz", "kHz", "MHz", "GHz", "M", "mM", "µM", "μM", "nM", "N",
    "L", "mL", "µL", "μL", "g", "mg", "kg", "µg", "μg", "ng", "min", "h", "s", "ms", "mm", "cm", "µm", "μm",
    "nm", "m", "K", "Pa", "kPa", "MPa", "bar", "mol", "mmol", "eq", "x", "rpm", "ppm", "kDa", "Da",
}
RE_ALPHANUM_CJK = regex.compile(
    r"(?<![A-Za-z\d])(?:"
    r"\d+[A-Za-z]+"
    r"|[A-Za-z]+\d+[A-Za-z]*"
    r")(?![A-Za-z\d])"
)

# Numeric symbols: ranges, ratios, percentages
RE_NUM_SYMBOL = regex.compile(
    r"\d+(?:[.,]\d+)?\s*[-–—~:]\s*\d+(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)?\s*%"
)

# Special symbols & units
RE_SYMBOL = regex.compile(
    r"[≥≤><＜＞\+×÷±@\$#＃\^\*®©™§µαβγδελΩ€£¥]|°C|°F|℃|℉|ºC|ºF"
)

# Duplicate punctuation (ignore valid ellipsis "...")
RE_DUP_PUNCT = regex.compile(r"([,;:，：。；%&\$@“”])\1|(?<!\.)\.\.(?!\.)")

# Mixed adjacent punctuation
RE_MIXED_PUNCT = regex.compile(r"([,.;:!?，：。；！？])([,.;:!?，：。；！？])")

# Duplicate whitespace
RE_DUP_SPACE = regex.compile(r"[ \u00a0]{2,}")


RE_HAS_CJK = regex.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def _count_literal_term(term: str, text: str, case_sensitive: bool) -> int:
    """
    Count literal term occurrences safely across BOTH CJK and European languages:
    - CJK terms (Chinese/Japanese/Korean) have no spaces between words -> substring count.
    - European / Latin terms -> Unicode letter boundary (?<!\\p{L})...(?!\\p{L}) to avoid 'art' matching 'part'.
    """
    if not term or not text:
        return 0
    flags = 0 if case_sensitive else regex.IGNORECASE
    if RE_HAS_CJK.search(term):
        return len(regex.findall(regex.escape(term), text, flags))
    pat = (
        (r"(?<!\p{L})" if term[0].isalpha() else "")
        + regex.escape(term)
        + (r"(?!\p{L})" if term[-1].isalpha() else "")
    )
    return len(regex.findall(pat, text, flags))


def _is_cjk(lang: str) -> bool:
    return any((lang or "").lower().startswith(p) for p in CJK_LANG_PREFIXES)


def _norm_basic(text: str) -> str:
    s = RE_MULTI_WS.sub("", text.lower())
    s = RE_TRAILING_PUNCT.sub("", s)
    return s.replace("\u00a0", "")


def _normalize_number(token: str) -> str:
    """
    Normalize European & English number formats to a canonical decimal string
    so 1,000.50 == 1.000,50 == 1 000,50 == 1'000.50.
    """
    s = token.replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace("'", "")
    if "." in s and "," in s:
        # Whichever appears last is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            # Likely European decimal (e.g., 3,5 or 12,75)
            s = s.replace(",", ".")
        elif all(len(p) == 3 for p in parts[1:]):
            # Likely thousands separator (e.g., 1,000 or 1,000,000)
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 and all(len(p) == 3 for p in parts[1:]):
            # European thousands (e.g. 1.000.000)
            s = s.replace(".", "")
    return s


def _abbrev_group_id(tok: str) -> Optional[int]:
    norm = re.sub(r"\s+", " ", tok.strip().lower())
    for idx, grp in enumerate(ABBREV_EQUIV_GROUPS):
        if norm in grp or norm.rstrip(".") + "." in grp:
            return idx
    return None


def _check_nested_brackets(src: str, tgt: str) -> List[str]:
    """Check balanced brackets & European quotes in target and compare counts against source."""
    errors: List[str] = []
    pair_defs = [
        ("(", ")", "Parentheses ()"),
        ("[", "]", "Square brackets []"),
        ("{", "}", "Curly braces {}"),
        ("（", "）", "Full-width parentheses （）"),
        ("【", "】", "Full-width brackets 【】"),
        ("«", "»", "Guillemets «»"),
        ("„", "“", "German/CE quotes „“"),
        ("¿", "?", "Spanish question marks ¿?"),
        ("¡", "!", "Spanish exclamation marks ¡!"),
    ]
    for opn, cls, label in pair_defs:
        s_open, s_close = src.count(opn), src.count(cls)
        t_open, t_close = tgt.count(opn), tgt.count(cls)
        # Check unbalanced in target (when balanced in source)
        if opn != cls and t_open != t_close:
            # Skip Spanish ?/! if there's no opening ¿/¡ in target (e.g. non-Spanish target)
            if opn in ("¿", "¡") and t_open == 0:
                continue
            errors.append(f"Unbalanced {label} in target ({t_open} open vs {t_close} close)")
        elif (s_open > 0 and s_open == s_close) and (t_open == 0 and t_close == 0) and opn in ("(", "[", "{"):
            # Only flag missing standard brackets if full-width equivalent also absent
            if opn == "(" and ("（" in tgt or "）" in tgt):
                continue
            if opn == "[" and ("【" in tgt or "】" in tgt):
                continue
            errors.append(f"{label} present in source ({s_open}) but missing in target")
    return errors


import re  # used for simple whitespace helper above


def run_qa_analysis(
    segments: List[Segment],
    categories: List[str],
    job_type: JobType,
    statuses: Optional[List[str]] = None,
    skip_locked: bool = False,
    min_caps_len: int = 2,
    terms: Optional[List[TermEntry]] = None,
    custom_src: str = "",
    custom_tgt: str = "",
    custom_regex: bool = False,
) -> Tuple[List[QAIssue], List[CategorySummary], GovernanceSummary, int]:
    """
    Execute Pass 1 (100% Local) QA checks across all loaded segments.
    Returns (issues, category_summaries, governance_summary, checked_count).
    """
    selected = [c for c in categories if c in CATEGORY_META]
    if not selected:
        selected = ["basic", "all_caps", "abbreviations", "numeric", "checklist"]

    status_filter = set(statuses) if statuses else None

    # Filter segments
    checked_segments: List[Segment] = []
    for seg in segments:
        if skip_locked and seg.locked:
            continue
        if status_filter and seg.status not in status_filter:
            continue
        checked_segments.append(seg)

    issues: List[QAIssue] = []
    issue_counter = 0

    def add_issue(
        category: str,
        seg: Segment,
        rule_hit: str,
        detail: str = "",
        severity: str = "warning",
        suggested_target: Optional[str] = None,
        group_id: Optional[str] = None,
        group_size: int = 0,
    ) -> None:
        nonlocal issue_counter
        issue_counter += 1
        pass2_capable = CATEGORY_META[category]["pass2_capable"]
        clean_sugg = suggested_target if (suggested_target and suggested_target != seg.target) else None
        issues.append(
            QAIssue(
                id=f"ISS-{issue_counter:04d}",
                category=category,
                sheet_name=CATEGORY_META[category]["sheet_name"],
                seg_id=seg.seg_id,
                file_name=seg.file_name,
                source=seg.source,
                target=seg.target,
                rule_hit=rule_hit,
                detail=detail,
                severity=severity,
                ai_eligible=(pass2_capable and job_type == JobType.PCT),
                source_lang=seg.source_lang,
                target_lang=seg.target_lang,
                group_id=group_id,
                group_size=group_size,
                suggested_target=clean_sugg,
                suggestion_source="local" if clean_sugg else None,
            )
        )

    # ------------------------------------------------------------------
    # 1. BASIC (Untranslated + O(N) Hash-Based Inconsistencies)
    # ------------------------------------------------------------------
    if "basic" in selected:
        by_norm_src: Dict[str, List[Tuple[Segment, str]]] = defaultdict(list)
        by_norm_tgt: Dict[str, List[Tuple[Segment, str]]] = defaultdict(list)

        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if ss and not ts:
                add_issue("basic", seg, "Untranslated", "Target segment is empty.", severity="error")
                continue
            if ss and ts and RE_HAS_LETTER.search(ss) and RE_HAS_LETTER.search(ts):
                ns = _norm_basic(ss)
                nt = _norm_basic(ts)
                if ns and nt:
                    by_norm_src[ns].append((seg, nt))
                    by_norm_tgt[nt].append((seg, ns))

        # Inconsistency in Target (same normalized source -> multiple distinct normalized targets)
        inc_t_num = 0
        for ns, group in by_norm_src.items():
            distinct_tgts = {nt for _, nt in group}
            if len(distinct_tgts) > 1:
                inc_t_num += 1
                gid = f"INC-T-{inc_t_num:03d}"
                for seg, _ in group:
                    add_issue(
                        "basic",
                        seg,
                        "Inconsistency in Target",
                        f"Same source translated {len(distinct_tgts)} different ways across {len(group)} segments.",
                        severity="warning",
                        group_id=gid,
                        group_size=len(group),
                    )

        # Inconsistency in Source (same normalized target -> multiple distinct normalized sources)
        inc_s_num = 0
        for nt, group in by_norm_tgt.items():
            distinct_srcs = {ns for _, ns in group}
            if len(distinct_srcs) > 1:
                inc_s_num += 1
                gid = f"INC-S-{inc_s_num:03d}"
                for seg, _ in group:
                    add_issue(
                        "basic",
                        seg,
                        "Inconsistency in Source",
                        f"Identical target used for {len(distinct_srcs)} different source segments.",
                        severity="info",
                        group_id=gid,
                        group_size=len(group),
                    )

    # Build fast lookup from loaded Termbase for cross-category false-positive suppression
    # (e.g. if an ALL-CAPS acronym is explicitly mapped in the China/EU termbase, don't flag it in ALL CAPS)
    tb_source_to_targets: Dict[str, List[str]] = defaultdict(list)
    if terms:
        for t in terms:
            if not t.is_regex and t.source:
                tlist = t.targets if t.targets else ([t.target] if t.target else [])
                tb_source_to_targets[t.source.strip().lower()].extend(tlist)

    def has_termbase_equivalent(token: str, target_text: str) -> bool:
        alts = tb_source_to_targets.get(token.strip().lower())
        if not alts:
            return False
        for alt in alts:
            if _count_literal_term(alt, target_text, case_sensitive=False) > 0:
                return True
        return False

    # ------------------------------------------------------------------
    # 2. TERM VERIFY (CJK-safe + European boundaries + TBX Synonyms & Forbidden Terms)
    # ------------------------------------------------------------------
    if "term_verify" in selected and terms:
        compiled_terms = []
        for t in terms:
            t_list = t.targets if t.targets else ([t.target] if t.target else [])
            if t.is_regex:
                try:
                    ps = regex.compile(t.source, regex.IGNORECASE)
                    pt_list = [regex.compile(x, regex.IGNORECASE) for x in t_list if x]
                    compiled_terms.append((t, t_list, ps, pt_list))
                except regex.error:
                    continue
            else:
                compiled_terms.append((t, t_list, None, []))

        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue
            for t, t_list, ps, pt_list in compiled_terms:
                if t.is_regex and ps:
                    sc = len(ps.findall(ss))
                    tc = sum(len(pt.findall(ts)) for pt in pt_list)
                else:
                    has_upper = any(ch.isupper() for ch in t.source + "".join(t_list))
                    sc = _count_literal_term(t.source, ss, case_sensitive=has_upper)
                    tc = sum(_count_literal_term(tt, ts, case_sensitive=has_upper) for tt in t_list)

                # Check forbidden target terms when source term appears
                if sc > 0 and t.forbidden_targets:
                    for bad_t in t.forbidden_targets:
                        if _count_literal_term(bad_t, ts, case_sensitive=False) > 0:
                            pref = t_list[0] if t_list else ""
                            sugg_bad = seg.target.replace(bad_t, pref, 1) if pref and bad_t in seg.target else None
                            add_issue(
                                "term_verify",
                                seg,
                                f"Forbidden: {bad_t}",
                                f"Forbidden termbase translation '{bad_t}' used for '{t.source}'." + (f" Preferred: '{pref}'." if pref else ""),
                                severity="error",
                                suggested_target=sugg_bad,
                            )

                if not t_list:
                    continue
                if sc != tc and (sc > 0 or tc > 0):
                    tgt_disp = " / ".join(t_list[:3])
                    if sc > tc:
                        detail = f"Source term '{t.source}' appears {sc}x, approved target '{tgt_disp}' appears {tc}x."
                        sev = "error"
                    elif sc == 0 and tc > 0:
                        detail = f"Target term '{tgt_disp}' appears {tc}x without source term '{t.source}'."
                        sev = "info"
                    else:
                        detail = f"Target term '{tgt_disp}' appears more often ({tc}x) than source '{t.source}' ({sc}x)."
                        sev = "warning"
                    add_issue("term_verify", seg, f"{t.source} → {tgt_disp} ({sc}:{tc})", detail, severity=sev)

    # ------------------------------------------------------------------
    # 3. ALL CAPS (Unicode-aware, filters ALL-CAPS patent headings to avoid noise,
    #    catches translated/dropped acronyms like GDR->DDR, AID->HILFE, NAL->Tageseinheit, SEI->sei)
    # ------------------------------------------------------------------
    if "all_caps" in selected:
        re_caps = regex.compile(rf"(?<!\p{{L}})\p{{Lu}}{{{max(1, min_caps_len)},}}(?!\p{{L}})")
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue

            # Detect if the entire source segment is an ALL-CAPS heading (e.g., "FIELD OF THE INVENTION")
            src_letters = regex.findall(r"\p{L}", ss)
            tgt_letters = regex.findall(r"\p{L}", ts)
            src_upper_ratio = sum(1 for c in src_letters if c.isupper()) / max(1, len(src_letters))
            tgt_upper_ratio = sum(1 for c in tgt_letters if c.isupper()) / max(1, len(tgt_letters))
            is_allcaps_heading = (len(src_letters) >= 4 and src_upper_ratio >= 0.85 and tgt_upper_ratio >= 0.70)

            s_hits = Counter(re_caps.findall(ss))
            t_hits = Counter(re_caps.findall(ts))
            missing = []
            for tok, cnt in s_hits.items():
                if t_hits[tok] >= cnt:
                    continue
                if is_allcaps_heading:
                    # In ALL-CAPS headings, ignore standard heading words and ordinary long words (>5 chars)
                    # while STILL checking short technical acronyms (like VAD, SNR, NAL, GDR, CMOS)
                    if tok in PATENT_HEADING_WORDS or len(tok) > 5:
                        continue
                if tok in PATENT_HEADING_WORDS and len(src_letters) <= 35:
                    # Standalone patent header labels like "DESCRIPTION (23.04.2024)" -> "BESCHREIBUNG (23.04.2024)"
                    continue
                if has_rte_equivalent(tok, ts, seg.target_lang):
                    continue
                if has_eu_acronym_equivalent(tok, ts):
                    continue
                if has_termbase_equivalent(tok, ts):
                    continue
                missing.append(tok)

            if missing:
                # Deterministic local fix if acronym exists in target with wrong casing (e.g., SEI -> sei)
                sugg = seg.target
                for tok in missing:
                    sugg = regex.sub(rf"(?<!\p{{L}}){regex.escape(tok)}(?!\p{{L}})", tok, sugg, flags=regex.IGNORECASE)
                add_issue(
                    "all_caps",
                    seg,
                    " | ".join(missing),
                    f"ALL-CAPS acronym(s) in source missing, translated, or wrong case in target: {', '.join(missing)}",
                    severity="warning",
                    suggested_target=sugg if sugg != seg.target else None,
                )

    # ------------------------------------------------------------------
    # 4. ABBREVIATIONS (Patent & European dotted + parenthesized abbreviations like (lsnr), (CTB), (CMOS))
    # ------------------------------------------------------------------
    if "abbreviations" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue

            s_abbrevs = RE_ABBREV_CI.findall(ss) + RE_ABBREV_CS.findall(ss)
            t_abbrevs = RE_ABBREV_CI.findall(ts) + RE_ABBREV_CS.findall(ts)
            t_lower = ts.lower()
            t_groups = {_abbrev_group_id(a) for a in t_abbrevs if _abbrev_group_id(a) is not None}

            flagged: List[str] = []
            sugg = seg.target

            # 4a. Dotted & unit abbreviations
            for abbr in s_abbrevs:
                a_norm = abbr.strip().lower()
                if a_norm in t_lower:
                    continue
                if has_rte_equivalent(abbr, ts, seg.target_lang):
                    continue
                gid = _abbrev_group_id(abbr)
                if gid is not None:
                    if gid in t_groups or any(eq in t_lower for eq in ABBREV_EQUIV_GROUPS[gid]):
                        continue
                if abbr not in flagged:
                    flagged.append(abbr)

            # 4b. Parenthesized technical abbreviations (e.g., (lsnr), (CTB), (CMOS), (MCTS))
            for p_abbr in RE_PAREN_ABBREV.findall(ss):
                p_low = p_abbr.lower()
                if p_low in COMMON_PAREN_WORDS:
                    continue
                # Must look like a technical abbreviation: all-caps, mixed-case, has digits, OR short consonant-heavy lowercase (like lsnr, ssnr)
                is_tech = (
                    p_abbr.isupper()
                    or (any(c.isupper() for c in p_abbr) and any(c.islower() for c in p_abbr))
                    or any(c.isdigit() for c in p_abbr)
                    or (len(p_abbr) <= 5 and sum(1 for c in p_low if c in "aeiou") <= 1)
                )
                if not is_tech:
                    continue
                # Check case-exact match in target (so lsnr -> Lsnr and SEI -> sei are caught!)
                if regex.search(rf"(?<!\p{{L}}){regex.escape(p_abbr)}(?!\p{{L}})", ts):
                    continue
                if has_rte_equivalent(p_abbr, ts, seg.target_lang) or has_eu_acronym_equivalent(p_abbr, ts) or has_termbase_equivalent(p_abbr, ts):
                    continue
                if p_abbr not in flagged:
                    flagged.append(p_abbr)
                    # If present with wrong case in target (e.g. Lsnr -> lsnr), offer deterministic local fix!
                    sugg = regex.sub(rf"(?<!\p{{L}}){regex.escape(p_abbr)}(?!\p{{L}})", p_abbr, sugg, flags=regex.IGNORECASE)

            if flagged:
                add_issue(
                    "abbreviations",
                    seg,
                    " | ".join(flagged),
                    f"Source abbreviation(s) missing, altered, or wrong case in target: {', '.join(flagged)}",
                    severity="warning",
                    suggested_target=sugg if sugg != seg.target else None,
                )

    # ------------------------------------------------------------------
    # 5. CAMEL CASE / PASCAL CASE (Unicode-aware)
    # ------------------------------------------------------------------
    if "camel_case" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue
            s_hits = Counter(RE_CAMEL.findall(ss))
            t_hits = Counter(RE_CAMEL.findall(ts))
            missing = [
                tok for tok, cnt in s_hits.items()
                if t_hits[tok] < cnt
                and not has_rte_equivalent(tok, ts, seg.target_lang)
                and not has_eu_acronym_equivalent(tok, ts)
            ]
            if missing:
                # Deterministic local fix: if a case-insensitive match exists in target, restore exact casing
                sugg = seg.target
                for tok in missing:
                    sugg = regex.sub(rf"(?<!\p{{L}}){regex.escape(tok)}(?!\p{{L}})", tok, sugg, flags=regex.IGNORECASE)
                add_issue(
                    "camel_case",
                    seg,
                    " | ".join(missing),
                    f"CamelCase/PascalCase identifier(s) missing or modified in target: {', '.join(missing)}",
                    severity="warning",
                    suggested_target=sugg if sugg != seg.target else None,
                )

    # ------------------------------------------------------------------
    # 6. NUMERIC (Locale-aware European decimal/thousands & CJK full-width/numeral rules)
    # ------------------------------------------------------------------
    if "numeric" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue
            pair_has_cjk = is_cjk_lang(seg.source_lang) or is_cjk_lang(seg.target_lang)
            allow_eu_comma = uses_eu_decimal_comma(seg.source_lang, seg.target_lang)

            ss_norm = normalize_fullwidth(normalize_super_sub(ss)) if pair_has_cjk else normalize_super_sub(ss)
            ts_norm = normalize_fullwidth(normalize_super_sub(ts)) if pair_has_cjk else normalize_super_sub(ts)
            s_num_re = RE_NUMBER_CJK if is_cjk_lang(seg.source_lang) else RE_NUMBER
            t_num_re = RE_NUMBER_CJK if is_cjk_lang(seg.target_lang) else RE_NUMBER
            s_raw = s_num_re.findall(ss_norm)
            t_raw = t_num_re.findall(ts_norm)
            s_norm = Counter(normalize_number_safe(n, allow_eu_decimal_comma=allow_eu_comma) for n in s_raw)
            t_norm = Counter(normalize_number_safe(n, allow_eu_decimal_comma=allow_eu_comma) for n in t_raw)
            # Pair up tokens whose readings overlap (e.g. EN '0.250' vs DE '0,250', EN '1,500' vs DE '1.500')
            def _cands(tok: str) -> set:
                base = normalize_number_safe(tok, allow_eu_decimal_comma=allow_eu_comma)
                c = {base}
                mm = regex.fullmatch(r"(\d{1,3})([.,])(\d{3})", normalize_fullwidth(tok))
                if allow_eu_comma and mm:
                    c.add(mm.group(1) + mm.group(3))            # thousands reading
                    c.add(mm.group(1) + "." + mm.group(3))      # decimal reading
                return c
            _t_left = [(_cands(n), normalize_number_safe(n, allow_eu_decimal_comma=allow_eu_comma)) for n in t_raw]
            _s_left = []
            for n in s_raw:
                sc = _cands(n)
                hit = next((k for k, (tc, _) in enumerate(_t_left) if sc & tc), None)
                if hit is None:
                    _s_left.append(normalize_number_safe(n, allow_eu_decimal_comma=allow_eu_comma))
                else:
                    _t_left.pop(hit)
            s_norm = Counter(_s_left)
            t_norm = Counter(v for _, v in _t_left)

            missing = [
                n for n, cnt in s_norm.items()
                if t_norm[n] < cnt
                and not is_small_number_spelled_in_text(n, ts_norm)
                and not (pair_has_cjk and is_cjk_small_number_spelled(n, ts_norm))
            ]
            extra = [
                n for n, cnt in t_norm.items()
                if s_norm[n] < cnt
                and not is_small_number_spelled_in_text(n, ss_norm)
                and not (pair_has_cjk and is_cjk_small_number_spelled(n, ss_norm))
            ]
            if missing or extra:
                parts = []
                if missing:
                    parts.append("Missing: " + ", ".join(missing))
                if extra:
                    parts.append("Extra: " + ", ".join(extra))
                tokens = " | ".join(missing + extra)
                # Deterministic local fix when there is an unambiguous 1-to-1 numeric substitution
                sugg = None
                if len(missing) == 1 and len(extra) == 1:
                    miss_val, ext_val = missing[0], extra[0]
                    t_orig = next(
                        (n for n in t_raw if normalize_number_safe(n, allow_eu_decimal_comma=allow_eu_comma) == ext_val),
                        ext_val,
                    )
                    rep_val = miss_val.replace(".", ",") if (allow_eu_comma and "," in t_orig and "." in miss_val) else miss_val
                    cand = regex.sub(rf"(?<!\d){regex.escape(t_orig)}(?!\d)", rep_val, seg.target, count=1)
                    if cand != seg.target:
                        sugg = cand
                add_issue("numeric", seg, tokens, "; ".join(parts), severity="error", suggested_target=sugg)

    # ------------------------------------------------------------------
    # 7. ALPHANUMERIC (Patent reference numerals, IPC/standard IDs like EP..806.3 / G.720.1, sub/superscripts & ordinals)
    # ------------------------------------------------------------------
    if "alphanum" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue

            # 7a. Patent & Technical Standard IDs whose dots MUST NOT be localized to decimal commas
            #     (e.g., EP 24 171 806.3 -> EP 24 171 806,3 or G.720.1 -> G.720,1)
            std_ids = RE_STANDARD_ID.findall(ss)
            if std_ids:
                bad_stds = [sid for sid in std_ids if sid not in ts]
                if bad_stds:
                    sugg_std = seg.target
                    for sid in bad_stds:
                        comma_form = sid.replace(".", ",")
                        if comma_form in sugg_std:
                            sugg_std = sugg_std.replace(comma_form, sid)
                        else:
                            # Also catch partial comma conversion like G.720,1 for G.720.1
                            last_dot = sid.rfind(".")
                            if last_dot > 0:
                                partial_comma = sid[:last_dot] + "," + sid[last_dot + 1 :]
                                if partial_comma in sugg_std:
                                    sugg_std = sugg_std.replace(partial_comma, sid)
                    add_issue(
                        "alphanum",
                        seg,
                        " | ".join(bad_stds),
                        f"Patent/Standard ID altered (dots must not become decimal commas): {', '.join(bad_stds)}",
                        severity="error",
                        suggested_target=sugg_std if sugg_std != seg.target else None,
                    )

            pair_has_cjk = is_cjk_lang(seg.source_lang) or is_cjk_lang(seg.target_lang)
            ss_norm = normalize_fullwidth(normalize_super_sub(ss)) if pair_has_cjk else normalize_super_sub(ss)
            ts_norm = normalize_fullwidth(normalize_super_sub(ts)) if pair_has_cjk else normalize_super_sub(ts)
            s_an_re = RE_ALPHANUM_CJK if is_cjk_lang(seg.source_lang) else RE_ALPHANUM
            t_an_re = RE_ALPHANUM_CJK if is_cjk_lang(seg.target_lang) else RE_ALPHANUM
            s_hits = Counter(s_an_re.findall(ss_norm))
            t_hits = Counter(t_an_re.findall(ts_norm))
            def _has_spaced_alphanum(tok: str, text: str) -> bool:
                """Treat valid spacing normalization (e.g. 2N <-> 2 N, 2x <-> 2 x, 50mL <-> 50 mL) as matched."""
                m_sp = regex.match(r"^(\d+)(\p{L}+)$", tok)
                if not m_sp:
                    return False
                num_p, let_p = m_sp.group(1), m_sp.group(2)
                # Only measurement units may be spaced ('400MHz' -> '400 MHz'). Chemical locants and
                # stereodescriptors must stay joined: '(1S)', '1H-pyrazole' are NOT units.
                if let_p not in _SPACEABLE_UNITS:
                    return False
                if regex.search(rf"(?<!\d){regex.escape(num_p)}[ \u00a0\u202f]+{regex.escape(let_p)}(?!\p{{L}})", text):
                    return True
                # Also allow '2x' <-> '2 ×' (multiplication sign)
                if let_p.lower() == "x" and regex.search(rf"(?<!\d){regex.escape(num_p)}[ \u00a0\u202f]*×", text):
                    return True
                return False

            missing = [
                tok for tok, cnt in s_hits.items()
                if t_hits[tok] < cnt
                and not _has_spaced_alphanum(tok, ts_norm)
                and not is_ordinal_matched(tok, ts_norm)
                and not (pair_has_cjk and is_cjk_ordinal_matched(tok, ts_norm))
                and not has_rte_equivalent(tok, ts_norm, seg.target_lang)
            ]
            if missing:
                # Deterministic local fix: if target has the bare number (e.g. '10' for '10a'), suggest restoring suffix
                # Guard against doubling an already-present spaced suffix (e.g. never turn '2 N' into '2N N')
                sugg = seg.target
                for tok in missing:
                    m_ref = regex.match(r"^(\d+)(\p{L}+)$", tok)
                    if m_ref:
                        num_part, let_part = m_ref.group(1), m_ref.group(2)
                        sugg = regex.sub(
                            rf"(?<!\d){regex.escape(num_part)}(?!\d|\p{{L}}|[ \u00a0\u202f]+{regex.escape(let_part)}\b)",
                            tok,
                            sugg,
                            count=1,
                        )
                add_issue(
                    "alphanum",
                    seg,
                    " | ".join(missing),
                    f"Alphanumeric code(s) / reference numeral(s) missing in target: {', '.join(missing)}",
                    severity="warning",
                    suggested_target=sugg if sugg != seg.target else None,
                )

    # ------------------------------------------------------------------
    # 8. NUMERIC SYMBOLS & RANGES (dash <-> 'bis'/'à'/'a'/'do', European spacing)
    # ------------------------------------------------------------------
    if "num_symbol" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue
            if is_cjk_lang(seg.source_lang) or is_cjk_lang(seg.target_lang):
                ss_norm = normalize_fullwidth(normalize_super_sub(ss))
                ts_norm = normalize_fullwidth(normalize_super_sub(ts))
            else:
                ss_norm = normalize_super_sub(ss)
                ts_norm = normalize_super_sub(ts)
            s_hits = RE_NUM_SYMBOL.findall(ss_norm)
            if not s_hits:
                continue
            t_hits = RE_NUM_SYMBOL.findall(ts_norm)

            def norm_ns(v: str) -> str:
                v = re.sub(r"\s+", "", v)
                v = v.replace("–", "-").replace("—", "-").replace(",", ".")
                return v

            t_norm = Counter(norm_ns(x) for x in t_hits)
            missing = [
                x for x in s_hits
                if t_norm[norm_ns(x)] == 0 and not range_present_in_target(x, ts_norm)
            ]
            if missing:
                add_issue(
                    "num_symbol",
                    seg,
                    " | ".join(missing),
                    f"Numeric range/ratio/percentage mismatch: {', '.join(missing)}",
                    severity="warning",
                )

    # ------------------------------------------------------------------
    # 9. SYMBOLS & UNITS (µ <-> μ, °C <-> ℃, ≥ <-> >=, × <-> x)
    # ------------------------------------------------------------------
    if "symbol" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue
            if is_cjk_lang(seg.source_lang) or is_cjk_lang(seg.target_lang):
                ss_sym = normalize_fullwidth(ss)
                ts_sym = normalize_fullwidth(ts)
            else:
                ss_sym, ts_sym = ss, ts
            s_hits = Counter(RE_SYMBOL.findall(ss_sym))
            t_hits = Counter(RE_SYMBOL.findall(ts_sym))
            missing = [
                tok for tok, cnt in s_hits.items()
                if t_hits[tok] < cnt and not symbol_present_in_target(tok, ts_sym)
            ]
            if missing:
                add_issue(
                    "symbol",
                    seg,
                    " | ".join(missing),
                    f"Symbol/unit mismatch between source and target: {', '.join(missing)}",
                    severity="warning",
                )

    # ------------------------------------------------------------------
    # 10. CHECKLIST (European Brackets/Quotes, Length, Punctuation, Spaces)
    # ------------------------------------------------------------------
    if "checklist" in selected:
        for seg in checked_segments:
            ss, ts = seg.source.strip(), seg.target.strip()
            if not ss or not ts or ss == ts:
                continue

            for b_err in _check_nested_brackets(ss, ts):
                add_issue("checklist", seg, "Bracket / Quote Pairing", b_err, severity="warning")

            # Length ratio check for non-CJK pairs
            if not _is_cjk(seg.target_lang) and not _is_cjk(seg.source_lang):
                if len(ss) >= 20 and len(ts) < len(ss) * 0.65:
                    add_issue(
                        "checklist",
                        seg,
                        "Length Ratio Anomaly",
                        f"Target ({len(ts)} chars) is significantly shorter than source ({len(ss)} chars).",
                        severity="warning",
                    )

            # Duplicate punctuation
            dups = RE_DUP_PUNCT.findall(ts)
            if dups:
                sugg_dp = regex.sub(r"([,;:，：。；%&\$@“”])\1+", r"\1", seg.target)
                sugg_dp = regex.sub(r"(?<!\.)\.\.(?!\.)", ".", sugg_dp)
                add_issue(
                    "checklist",
                    seg,
                    "Duplicate Punctuation",
                    "Repeated punctuation mark found in target segment.",
                    severity="warning",
                    suggested_target=sugg_dp,
                )

            # Mixed adjacent punctuation
            for m in RE_MIXED_PUNCT.finditer(ts):
                if m.group(1) != m.group(2):
                    # Allow common abbreviations followed by comma/semicolon e.g. "etc., " or "e.g., "
                    if m.group(1) == "." and m.group(2) in (",", ";", ":"):
                        continue
                    add_issue(
                        "checklist",
                        seg,
                        "Mixed Punctuation",
                        f"Adjacent mixed punctuation '{m.group(0)}' in target.",
                        severity="warning",
                    )
                    break

            # Duplicate whitespace (skip single CJK spacing variations, flag repeated spaces)
            if RE_DUP_SPACE.search(ts):
                sugg_ws = RE_DUP_SPACE.sub(" ", seg.target)
                add_issue(
                    "checklist",
                    seg,
                    "Duplicate Whitespace",
                    "Multiple consecutive spaces detected in target segment.",
                    severity="info",
                    suggested_target=sugg_ws,
                )

            # CJK-specific checklist rules (ported from Max's BET VBA VMod_CheckList.bas)
            if is_cjk_lang(seg.source_lang) or is_cjk_lang(seg.target_lang):
                for c_hit, c_detail, c_sugg in check_cjk_checklist_rules(ss, ts, seg.source_lang, seg.target_lang):
                    add_issue("checklist", seg, c_hit, c_detail, severity="warning", suggested_target=c_sugg)

    # ------------------------------------------------------------------
    # 11. CUSTOM PATTERN SEARCH (with pre-validation & timeout guard)
    # ------------------------------------------------------------------
    if "custom" in selected:
        src_pat_str = custom_src.strip()
        tgt_pat_str = custom_tgt.strip()
        pat_src = pat_tgt = None
        if custom_regex:
            if src_pat_str:
                try:
                    pat_src = regex.compile(src_pat_str, regex.IGNORECASE)
                except regex.error as exc:
                    raise ValueError(f"Invalid Custom Source regex '{src_pat_str}': {exc}") from exc
            if tgt_pat_str:
                try:
                    pat_tgt = regex.compile(tgt_pat_str, regex.IGNORECASE)
                except regex.error as exc:
                    raise ValueError(f"Invalid Custom Target regex '{tgt_pat_str}': {exc}") from exc

        if src_pat_str and tgt_pat_str:
            for seg in checked_segments:
                ss, ts = seg.source.strip(), seg.target.strip()
                if not ss or not ts:
                    continue
                if custom_regex and pat_src is not None and pat_tgt is not None:
                    try:
                        sc = len(pat_src.findall(ss, timeout=1.0))
                        tc = len(pat_tgt.findall(ts, timeout=1.0))
                    except TimeoutError as exc:
                        raise ValueError(
                            "Custom regex timed out (possible catastrophic backtracking). Please simplify the expression."
                        ) from exc
                else:
                    sc = ss.lower().count(src_pat_str.lower())
                    tc = ts.lower().count(tgt_pat_str.lower())
                if sc != tc and (sc > 0 or tc > 0):
                    add_issue(
                        "custom",
                        seg,
                        f"{src_pat_str} → {tgt_pat_str} ({sc}:{tc})",
                        f"Custom pattern mismatch: source={sc}, target={tc}.",
                        severity="info",
                    )

    # ------------------------------------------------------------------
    # Build Category & Governance Summaries
    # ------------------------------------------------------------------
    counts_by_cat = Counter(i.category for i in issues)
    cat_summaries = [
        CategorySummary(
            key=cat,
            label=CATEGORY_META[cat]["label"],
            sheet_name=CATEGORY_META[cat]["sheet_name"],
            description=CATEGORY_META[cat]["description"],
            issue_count=counts_by_cat[cat],
            pass2_capable=CATEGORY_META[cat]["pass2_capable"],
            status="issues" if counts_by_cat[cat] > 0 else "clean",
        )
        for cat in selected
    ]

    ai_eligible_issues = [i for i in issues if i.ai_eligible]
    unique_ai_segs = {(i.file_name, i.seg_id) for i in ai_eligible_issues}
    total_checked = len(checked_segments)
    kept_local = max(0, total_checked - len(unique_ai_segs))
    reduction_pct = round((kept_local / total_checked) * 100, 1) if total_checked > 0 else 100.0

    # Build token-optimized, scrubbed Pass 2 batch plan for Governance Preview & Execution
    batches, token_budget, _ = build_pass2_plan(issues, job_type)
    creds_ready = is_enterprise_ai_configured()

    if job_type == JobType.PCT:
        policy_banner = (
            "PCT / EP Job: Pass 1 runs 100% locally. Flagged token hits are eligible for Governed Enterprise AI Pass 2 "
            "(scrubbed, deduplicated, context-windowed batches)."
        )
    else:
        policy_banner = (
            "DCT Job (Strict Local-Only): AI Pass 2 is LOCKED OFF by policy. "
            "Zero segments or metadata can leave local processing."
        )

    # Count source words locally for accurate tokens-per-1k-words telemetry
    source_word_count = sum(len(regex.findall(r"\p{L}+|\d+", seg.source)) for seg in checked_segments)

    primary_src = next((s.source_lang for s in segments if s.source_lang), "")
    primary_tgt = next((s.target_lang for s in segments if s.target_lang), "")
    _, primary_profile_label = resolve_rule_profile(primary_src, primary_tgt)

    governance = GovernanceSummary(
        job_type=job_type,
        ai_allowed_by_policy=(job_type == JobType.PCT),
        ai_active=creds_ready and (job_type == JobType.PCT),
        ai_credentials_configured=creds_ready,
        policy_banner=policy_banner,
        planned_endpoint="RWS Gemini Enterprise Plus Agent Framework (Credentials via Env Vars)",
        rule_profile=primary_profile_label,
        source_word_count=source_word_count,
        total_segments_parsed=len(segments),
        segments_checked=total_checked,
        total_issues=len(issues),
        ai_eligible_issues=len(ai_eligible_issues),
        segments_kept_local_only=kept_local,
        data_minimization_pct=reduction_pct,
        token_budget=token_budget,
        sample_batches=batches[:3],
    )

    return issues, cat_summaries, governance, total_checked
