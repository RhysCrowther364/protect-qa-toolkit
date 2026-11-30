from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set

DATA_PATH = Path(__file__).resolve().parent / "data" / "rte_equivalents.json"
DEFAULT_RTE_CONFIG_DIR = Path(r"c:\Users\rcrowther\.vscode\rte-tagger\config")

# Map Trados Enterprise / BCP-47 language tags to RTE workbook 2-letter target codes
LOCALE_TO_RTE_CODE: Dict[str, str] = {
    "bg": "BG",
    "cs": "CS",
    "de": "DE",
    "et": "ET",
    "es-mx": "SP",
    "es-419": "SP",
    "es": "ES",
    "el": "EL",
    "fr": "FR",
    "it": "IT",
    "pl": "PL",
    "pt-br": "BR",
    "pt": "PT",
    "ro": "RO",
    "sk": "SK",
    "sr": "SR",
    "tr": "TR",
    "id": "IN",
    "th": "TH",
    "ka": "KA",
    "ru": "RU",
    "uk": "UK",
    "vi": "VI",
}

_CACHE: Optional[Dict[str, Dict[str, List[str]]]] = None


def locale_to_rte_code(lang_tag: str) -> Optional[str]:
    if not lang_tag:
        return None
    norm = lang_tag.strip().lower().replace("_", "-")
    if norm in LOCALE_TO_RTE_CODE:
        return LOCALE_TO_RTE_CODE[norm]
    base = norm.split("-", 1)[0]
    return LOCALE_TO_RTE_CODE.get(base)


def build_snapshot_from_rte_readonly(rte_config_dir: Path = DEFAULT_RTE_CONFIG_DIR) -> Dict[str, Dict[str, List[str]]]:
    """
    Read-only extraction of reviewed abbreviation/term equivalents from rte-tagger/config.
    Never modifies any file in rte-tagger or rte-analysis.
    """
    wb_path = rte_config_dir / "translation_workbook.json"
    dec_path = rte_config_dir / "translation_decisions.json"
    fb_path = rte_config_dir / "macro_translation_fallbacks.json"

    if not wb_path.exists():
        return {}

    wb = json.loads(wb_path.read_text(encoding="utf-8"))
    dec = json.loads(dec_path.read_text(encoding="utf-8")) if dec_path.exists() else {}
    fb = json.loads(fb_path.read_text(encoding="utf-8")) if fb_path.exists() else {}

    equivs: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
    row_to_sources: Dict[int, str] = {}

    for rec in wb.get("records", []):
        st = (rec.get("source_term") or rec.get("source") or "").strip()
        if not st or len(st) > 40:
            continue
        row_num = rec.get("row")
        if row_num is not None:
            row_to_sources[row_num] = st
        st_low = st.lower()
        for lang_code, tinfo in (rec.get("targets") or {}).items():
            if not isinstance(tinfo, dict):
                continue
            val = (tinfo.get("value") or tinfo.get("raw") or "").strip()
            status = (tinfo.get("status") or "").lower()
            if val and val.lower() not in ("", "n/a", "none", "tbc", "?") and "block" not in status:
                for part in val.split("/"):
                    p = part.strip()
                    if p:
                        equivs[st_low][lang_code.upper()].add(p)
                        equivs[st_low]["ANY"].add(p)

    for d in dec.get("decisions", []):
        if d.get("action") not in ("mapping", "unchanged", "identity"):
            continue
        lc = (d.get("target_code") or "").upper()
        tgt = (d.get("target") or "").strip()
        aliases = list(d.get("source_aliases") or [])
        for rnum in (d.get("rows") or []):
            if rnum in row_to_sources and row_to_sources[rnum] not in aliases:
                aliases.append(row_to_sources[rnum])
        for al in aliases:
            al_low = str(al).strip().lower()
            if not al_low:
                continue
            val = tgt if tgt else str(al).strip()
            if val and lc:
                equivs[al_low][lc].add(val)
                equivs[al_low]["ANY"].add(val)

    for entry in fb.get("entries", []):
        lc = (entry.get("target_code") or "").upper()
        rnum = entry.get("row")
        st = row_to_sources.get(rnum, "")
        for ev in (entry.get("evidence") or []):
            src = (ev.get("source_text") or st or "").strip().lower()
            tgt = (ev.get("target") or "").strip()
            if src and tgt and lc:
                equivs[src][lc].add(tgt)
                equivs[src]["ANY"].add(tgt)

    serialized = {
        src: {lc: sorted(vals) for lc, vals in lmap.items()}
        for src, lmap in sorted(equivs.items())
    }

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(
        json.dumps(
            {
                "provenance": {
                    "workbook_version": wb.get("version"),
                    "decisions_version": dec.get("version"),
                    "fallbacks_version": fb.get("version"),
                    "note": "Read-only derived snapshot from rte-tagger/config for local Pass 1 false-positive suppression.",
                },
                "equivalents": serialized,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return serialized


def load_rte_equivalents() -> Dict[str, Dict[str, List[str]]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    if DATA_PATH.exists():
        raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        _CACHE = raw.get("equivalents", {})
    else:
        _CACHE = build_snapshot_from_rte_readonly()
    return _CACHE


def has_rte_equivalent(token: str, target_text: str, target_lang: str) -> bool:
    """
    Return True if `token` has a reviewed RTE target-language equivalent present in `target_text`.
    Example: EN 'NMR' -> FR 'RMN', EN 'e.g.' -> DE 'z.B.', EN 'RT' -> 'tR' / 'RZ'.
    """
    equivs = load_rte_equivalents()
    key = token.strip().lower()
    lmap = equivs.get(key) or equivs.get(key.rstrip("."))
    if not lmap:
        return False

    rte_code = locale_to_rte_code(target_lang)
    candidates = lmap.get(rte_code, []) if rte_code else lmap.get("ANY", [])
    if not candidates and rte_code:
        # Fallback to ANY only if exact target code had no entry
        candidates = lmap.get("ANY", [])

    t_low = target_text.lower()
    for cand in candidates:
        c_low = cand.strip().lower()
        if c_low and c_low in t_low:
            return True
    return False
