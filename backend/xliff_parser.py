from __future__ import annotations

import csv
import io
import re
from typing import List, Tuple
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


def parse_xliff_bytes(file_name: str, data: bytes) -> Tuple[List[Segment], str, str]:
    """
    Parse a Trados Enterprise .sdlxliff or standard .xliff file from bytes.
    Supports arbitrarily deep <g> nesting and both <group>/<trans-unit> and direct <trans-unit>.
    """
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(data, parser=parser)
    if root is None:
        raise ValueError(f"Could not parse XML in '{file_name}'.")

    segments: List[Segment] = []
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
                    tid = (tu.get("id") or str(len(segments) + 1)).strip()
                    src_text = _extract_clean_text(src_el[0])
                    tgt_text = _extract_clean_text(tgt_el[0]) if tgt_el else ""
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

        # 2. XLIFF 2.0 fallback (<unit><segment>)
        if not trans_units:
            for idx, seg_el in enumerate(fnode.xpath(".//*[local-name()='unit']/*[local-name()='segment']")):
                sid = (seg_el.get("id") or str(idx + 1)).strip()
                src_el = seg_el.xpath("./*[local-name()='source']")
                tgt_el = seg_el.xpath("./*[local-name()='target']")
                if src_el:
                    src_text = _extract_clean_text(src_el[0])
                    tgt_text = _extract_clean_text(tgt_el[0]) if tgt_el else ""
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

    return segments, file_src_lang, file_tgt_lang


def parse_termlist_bytes(file_name: str, data: bytes) -> List[TermEntry]:
    """Parse an optional Term List from .xlsx or .csv (Cols: Source, Target, [Regex Y/N])."""
    entries: List[TermEntry] = []
    lower = file_name.lower()

    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if not row or len(row) < 2:
                continue
            src = str(row[0] or "").replace("\u00a0", " ").strip()
            tgt = str(row[1] or "").replace("\u00a0", " ").strip()
            flag = str(row[2] or "").strip().lower() if len(row) > 2 else ""
            if not src or not tgt:
                continue
            if row_idx == 1 and src.lower() in ("source", "source term", "src", "term"):
                continue
            entries.append(TermEntry(source=src, target=tgt, is_regex=(flag == "y")))
        wb.close()
    elif lower.endswith(".csv") or lower.endswith(".tsv"):
        text = data.decode("utf-8-sig", errors="replace")
        delim = "\t" if lower.endswith(".tsv") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for row_idx, row in enumerate(reader, start=1):
            if len(row) < 2:
                continue
            src = row[0].replace("\u00a0", " ").strip()
            tgt = row[1].replace("\u00a0", " ").strip()
            flag = row[2].strip().lower() if len(row) > 2 else ""
            if not src or not tgt:
                continue
            if row_idx == 1 and src.lower() in ("source", "source term", "src", "term"):
                continue
            entries.append(TermEntry(source=src, target=tgt, is_regex=(flag == "y")))

    # Sort non-regex first, longest source first (matches V_Sort.bas behavior)
    entries.sort(key=lambda e: (1 if e.is_regex else 0, -len(e.source)))
    return entries
