from __future__ import annotations

import csv
import io
import re
from typing import List, Optional, Tuple
from lxml import etree
import openpyxl

from .models import Segment, TermEntry

# Trados Enterprise / SDLXLIFF namespaces
SDL_NS = "http://sdl.com/FileTypes/SdlXliff/1.0"
XLIFF_12_NS = "urn:oasis:names:tc:xliff:document:1.2"


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _extract_clean_text(node: etree._Element) -> str:
    """
    Recursively extract visible text from an SDLXLIFF/XLIFF segment node.
    - Ignores tracked deletions (mrk mtype='x-sdl-deleted') and comments (x-sdl-comment).
    - Preserves text inside <g>, <mrk mtype='x-sdl-added'>, <mrk mtype='x-sdl-location'>, etc.
    - Safely skips inline placeholder tags like <x/>, <ph/>, <bpt/>, <ept/> without corrupting entities.
    """
    parts: List[str] = []

    def walk(el: etree._Element) -> None:
        lname = _local_name(el.tag)
        if lname == "mrk":
            mtype = (el.get("mtype") or "").lower()
            if mtype in ("x-sdl-deleted", "x-sdl-comment"):
                return
        if lname in ("ph", "bpt", "ept", "it", "x", "bx", "ex"):
            # Placeholder tags contain formatting codes, not translatable text
            return

        if el.text:
            parts.append(el.text)
        for child in el:
            walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(node)
    text = "".join(parts)
    # Normalize internal newlines/tabs to single spaces while preserving spaces
    text = re.sub(r"[\r\n\t]+", " ", text)
    return text


def parse_xliff_bytes_detailed(file_name: str, data: bytes) -> Tuple[List[Segment], str, str, Optional[str], int]:
    """
    Parse a Trados Enterprise .sdlxliff or standard .xliff file from bytes.
    - Parses strictly first; falls back to recover=True only if XML is damaged/truncated
      and returns a parse_warning describing the error count and first error line.
    - Skips empty structural <trans-unit> nodes (without <seg-source>) that have no visible text,
      so segment counts match Trados Enterprise.
    Returns (segments, source_lang, target_lang, parse_warning, structural_units_skipped).
    """
    parse_warning: Optional[str] = None
    strict_parser = etree.XMLParser(recover=False, resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(data, parser=strict_parser)
    except etree.XMLSyntaxError as first_exc:
        recover_parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, huge_tree=True)
        root = etree.fromstring(data, parser=recover_parser)
        err_count = len(recover_parser.error_log) or 1
        first_line = (
            recover_parser.error_log[0].line
            if len(recover_parser.error_log) > 0
            else (first_exc.lineno or "?")
        )
        parse_warning = (
            f"Damaged or truncated XML in '{file_name}': parsed in recovery mode with "
            f"{err_count} XML error(s) (first error at line {first_line}). "
            "Some segments may be missing and _QA XLIFF export is blocked for this file."
        )

    if root is None:
        raise ValueError(f"Could not parse XML in '{file_name}'.")

    segments: List[Segment] = []
    structural_units_skipped = 0
    file_src_lang = ""
    file_tgt_lang = ""

    file_nodes = root.xpath(".//*[local-name()='file']")
    if not file_nodes:
        file_nodes = [root]

    for fnode in file_nodes:
        src_lang = fnode.get("source-language") or fnode.get("srcLang") or ""
        tgt_lang = fnode.get("target-language") or fnode.get("trgLang") or ""
        if src_lang and not file_src_lang:
            file_src_lang = src_lang
        if tgt_lang and not file_tgt_lang:
            file_tgt_lang = tgt_lang

        # 1. Try SDLXLIFF / XLIFF 1.2 <trans-unit>
        trans_units = fnode.xpath(".//*[local-name()='trans-unit']")
        for tu in trans_units:
            # Build map of sdl:seg metadata keyed by id
            seg_meta = {}
            for sdef in tu.xpath(".//*[local-name()='seg-defs']/*[local-name()='seg']"):
                sid = (sdef.get("id") or "").strip()
                conf = sdef.get("conf") or "NotTranslated"
                locked = (sdef.get("locked") or "false").lower() == "true"
                if sid:
                    seg_meta[sid] = (conf, locked)

            seg_sources = tu.xpath(".//*[local-name()='seg-source']//*[local-name()='mrk' and @mtype='seg']")
            targets = tu.xpath(".//*[local-name()='target']//*[local-name()='mrk' and @mtype='seg']")

            if seg_sources:
                tgt_by_mid = {
                    (t.get("mid") or "").replace("_x0020_", "").strip(): t
                    for t in targets
                }
                for idx, s_mrk in enumerate(seg_sources):
                    mid = (s_mrk.get("mid") or str(idx + 1)).replace("_x0020_", "").strip()
                    t_mrk = tgt_by_mid.get(mid)
                    if t_mrk is None and idx < len(targets):
                        t_mrk = targets[idx]

                    src_text = _extract_clean_text(s_mrk)
                    tgt_text = _extract_clean_text(t_mrk) if t_mrk is not None else ""
                    conf, locked = seg_meta.get(mid, ("NotTranslated", False))
                    segments.append(
                        Segment(
                            file_name=file_name,
                            seg_id=mid,
                            source=src_text,
                            target=tgt_text,
                            status=conf,
                            locked=locked,
                            source_lang=src_lang,
                            target_lang=tgt_lang,
                        )
                    )
            else:
                # Standard XLIFF 1.2 without <seg-source>/<mrk mtype='seg'>
                src_el = tu.xpath("./*[local-name()='source']")
                tgt_el = tu.xpath("./*[local-name()='target']")
                if src_el:
                    src_text = _extract_clean_text(src_el[0])
                    tgt_text = _extract_clean_text(tgt_el[0]) if tgt_el else ""
                    # Drop empty SDLXLIFF structural trans-units that contain only formatting/no text
                    if not src_text.strip() and not tgt_text.strip():
                        structural_units_skipped += 1
                        continue
                    tid = (tu.get("id") or str(len(segments) + 1)).strip()
                    state = (tgt_el[0].get("state") if tgt_el else None) or ("Translated" if tgt_text.strip() else "NotTranslated")
                    segments.append(
                        Segment(
                            file_name=file_name,
                            seg_id=tid,
                            source=src_text,
                            target=tgt_text,
                            status=state,
                            locked=(tu.get("translate") or "yes").lower() == "no",
                            source_lang=src_lang,
                            target_lang=tgt_lang,
                        )
                    )
                else:
                    structural_units_skipped += 1

        # 2. XLIFF 2.0 fallback (<unit><segment>)
        if not trans_units:
            for idx, seg_el in enumerate(fnode.xpath(".//*[local-name()='unit']/*[local-name()='segment']")):
                sid = (seg_el.get("id") or str(idx + 1)).strip()
                src_el = seg_el.xpath("./*[local-name()='source']")
                tgt_el = seg_el.xpath("./*[local-name()='target']")
                if src_el:
                    src_text = _extract_clean_text(src_el[0])
                    tgt_text = _extract_clean_text(tgt_el[0]) if tgt_el else ""
                    if not src_text.strip() and not tgt_text.strip():
                        structural_units_skipped += 1
                        continue
                    state = seg_el.get("state") or ("Translated" if tgt_text.strip() else "NotTranslated")
                    segments.append(
                        Segment(
                            file_name=file_name,
                            seg_id=sid,
                            source=src_text,
                            target=tgt_text,
                            status=state,
                            locked=False,
                            source_lang=src_lang,
                            target_lang=tgt_lang,
                        )
                    )

    return segments, file_src_lang, file_tgt_lang, parse_warning, structural_units_skipped


def parse_xliff_bytes(file_name: str, data: bytes) -> Tuple[List[Segment], str, str]:
    """Backwards-compatible wrapper returning (segments, source_lang, target_lang)."""
    segments, src_lang, tgt_lang, _warn, _skipped = parse_xliff_bytes_detailed(file_name, data)
    return segments, src_lang, tgt_lang


# Language name / code aliases for auto-detecting columns in multi-language Trados Enterprise Excel termbases
_LANG_HEADER_ALIASES = {
    "en": {"en", "en-us", "en-gb", "english", "eng", "source", "source term", "sourceterm"},
    "zh": {"zh", "zh-cn", "zh-tw", "zh-hk", "chinese", "chs", "cht", "simplified chinese", "traditional chinese", "中文"},
    "ja": {"ja", "ja-jp", "japanese", "jp", "jpn", "日本語"},
    "ko": {"ko", "ko-kr", "korean", "kr", "kor", "한국어"},
    "de": {"de", "de-de", "de-at", "de-ch", "german", "deu", "ger", "deutsch"},
    "fr": {"fr", "fr-fr", "fr-ca", "fr-ch", "french", "fra", "fre", "français"},
    "es": {"es", "es-es", "es-mx", "es-419", "spanish", "spa", "español"},
    "it": {"it", "it-it", "italian", "ita", "italiano"},
    "pt": {"pt", "pt-pt", "pt-br", "portuguese", "por", "português"},
    "nl": {"nl", "nl-nl", "nl-be", "dutch", "nld"},
    "pl": {"pl", "pl-pl", "polish", "pol", "polski"},
    "ru": {"ru", "ru-ru", "russian", "rus"},
    "cs": {"cs", "cs-cz", "czech", "ces"},
    "ro": {"ro", "ro-ro", "romanian", "ron"},
    "sv": {"sv", "sv-se", "swedish", "swe"},
    "tr": {"tr", "tr-tr", "turkish", "tur"},
}


def _lang_base(tag: str) -> str:
    return (tag or "").strip().lower().replace("_", "-").split("-", 1)[0]


def _header_matches_lang(header: str, lang_tag: str) -> bool:
    if not header or not lang_tag:
        return False
    h = header.strip().lower().replace("_", "-")
    lt = lang_tag.strip().lower().replace("_", "-")
    if h == lt:
        return True
    base = _lang_base(lt)
    aliases = _LANG_HEADER_ALIASES.get(base, {base})
    return h in aliases or h.startswith(base + "-")


def _parse_tbx_bytes(data: bytes, source_lang: str, target_lang: str) -> List[TermEntry]:
    """Parse Trados Enterprise / MultiTerm .tbx (v2/v3) or MultiTerm XML termbase."""
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(data, parser=parser)
    if root is None:
        return []

    src_base = _lang_base(source_lang)
    tgt_base = _lang_base(target_lang)
    entries: List[TermEntry] = []

    concept_nodes = root.xpath(".//*[local-name()='termEntry' or local-name()='conceptEntry']")
    for cnode in concept_nodes:
        lang_sets = cnode.xpath("./*[local-name()='langSet' or local-name()='langSec']")
        src_terms: List[str] = []
        tgt_ok: List[str] = []
        tgt_forbidden: List[str] = []

        for ls in lang_sets:
            ltag = (
                ls.get("{http://www.w3.org/XML/1998/namespace}lang")
                or ls.get("lang")
                or ls.get("xml:lang")
                or ""
            )
            lbase = _lang_base(ltag)

            # Extract term groups (<tig>, <ntig>, <termSec>)
            t_groups = ls.xpath(".//*[local-name()='tig' or local-name()='ntig' or local-name()='termSec']")
            if not t_groups:
                t_groups = [ls]

            found_ok: List[str] = []
            found_bad: List[str] = []
            for tg in t_groups:
                t_els = tg.xpath(".//*[local-name()='term']")
                # Check administrativeStatus / usage notes for forbidden terms
                notes = [
                    "".join(n.itertext()).strip().lower()
                    for n in tg.xpath(".//*[local-name()='termNote' or local-name()='descrip']")
                ]
                is_forbidden = any(
                    any(bad in nt for bad in ("forbidden", "prohibited", "donotuse", "do not use", "notrecommended", "deprecated"))
                    for nt in notes
                )
                for tel in t_els:
                    txt = "".join(tel.itertext()).replace("\u00a0", " ").strip()
                    if not txt:
                        continue
                    if is_forbidden:
                        if txt not in found_bad:
                            found_bad.append(txt)
                    else:
                        if txt not in found_ok:
                            found_ok.append(txt)

            if src_base and lbase == src_base:
                src_terms.extend([t for t in found_ok if t not in src_terms])
            elif tgt_base and lbase == tgt_base:
                tgt_ok.extend([t for t in found_ok if t not in tgt_ok])
                tgt_forbidden.extend([t for t in found_bad if t not in tgt_forbidden])
            elif not src_base and not src_terms:
                src_terms.extend(found_ok)
            elif not tgt_base and not tgt_ok:
                tgt_ok.extend(found_ok)
                tgt_forbidden.extend(found_bad)

        for st in src_terms:
            if tgt_ok or tgt_forbidden:
                entries.append(
                    TermEntry(
                        source=st,
                        target=tgt_ok[0] if tgt_ok else "",
                        targets=tgt_ok,
                        forbidden_targets=tgt_forbidden,
                        is_regex=False,
                    )
                )

    entries.sort(key=lambda e: -len(e.source))
    return entries


def parse_termlist_bytes(
    file_name: str,
    data: bytes,
    source_lang: str = "",
    target_lang: str = "",
) -> List[TermEntry]:
    """
    Parse a Termbase / Term List from:
      - Trados Enterprise / MultiTerm .tbx or .xml
      - Multi-language .xlsx (auto-detects Source/Target columns by language header)
      - Classic 3-column BET Excel/CSV TermList (SourceTerm | TargetTerm | Regex Y/N)
    """
    entries: List[TermEntry] = []
    lower = file_name.lower()

    if lower.endswith(".tbx") or lower.endswith(".xml"):
        return _parse_tbx_bytes(data, source_lang, target_lang)

    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            return []

        header = [str(c or "").strip() for c in rows[0]]
        src_col, tgt_col, regex_col = 0, 1, 2
        start_row = 0

        # Detect multi-language Excel termbase headers (e.g. en-US, zh-CN, de-DE)
        matched_src = next((i for i, h in enumerate(header) if _header_matches_lang(h, source_lang)), None)
        matched_tgt = next((i for i, h in enumerate(header) if i != matched_src and _header_matches_lang(h, target_lang)), None)

        if matched_src is not None and matched_tgt is not None:
            src_col, tgt_col = matched_src, matched_tgt
            regex_col = next((i for i, h in enumerate(header) if "regex" in h.lower()), -1)
            start_row = 1
        elif header and header[0].lower() in ("source", "source term", "sourceterm", "src", "term"):
            start_row = 1

        for row in rows[start_row:]:
            if not row or max(src_col, tgt_col) >= len(row):
                continue
            src = str(row[src_col] or "").replace("\u00a0", " ").strip()
            tgt_raw = str(row[tgt_col] or "").replace("\u00a0", " ").strip()
            flag = str(row[regex_col] or "").strip().lower() if (regex_col >= 0 and regex_col < len(row)) else ""
            if not src or not tgt_raw:
                continue
            is_rx = flag == "y"
            tgt_list = [tgt_raw] if is_rx else [p.strip() for p in tgt_raw.split("|") if p.strip()]
            entries.append(TermEntry(source=src, target=tgt_list[0], targets=tgt_list, is_regex=is_rx))

    elif lower.endswith(".csv") or lower.endswith(".tsv"):
        text = data.decode("utf-8-sig", errors="replace")
        delim = "\t" if lower.endswith(".tsv") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for row_idx, row in enumerate(reader, start=1):
            if len(row) < 2:
                continue
            src = row[0].replace("\u00a0", " ").strip()
            tgt_raw = row[1].replace("\u00a0", " ").strip()
            flag = row[2].strip().lower() if len(row) > 2 else ""
            if not src or not tgt_raw:
                continue
            if row_idx == 1 and src.lower() in ("source", "source term", "sourceterm", "src", "term"):
                continue
            is_rx = flag == "y"
            tgt_list = [tgt_raw] if is_rx else [p.strip() for p in tgt_raw.split("|") if p.strip()]
            entries.append(TermEntry(source=src, target=tgt_list[0], targets=tgt_list, is_regex=is_rx))

    # Sort non-regex first, longest source first (matches V_Sort.bas behavior)
    entries.sort(key=lambda e: (1 if e.is_regex else 0, -len(e.source)))
    return entries
