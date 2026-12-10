from __future__ import annotations

import difflib
import io
import zipfile
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from lxml import etree

from .xliff_parser import _extract_clean_text


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if "}" in tag else tag


@dataclass
class _CharLoc:
    run_idx: int
    raw_start: int
    raw_end: int
    cross_run: bool = False


def _collect_visible_runs(node: etree._Element) -> List[Tuple[etree._Element, str]]:
    """
    Collect all (element, attr) pairs ('text' or 'tail') in the exact traversal order
    that xliff_parser._extract_clean_text() reads them.
    """
    runs: List[Tuple[etree._Element, str]] = []

    def walk(el: etree._Element) -> None:
        lname = _local_name(el.tag)
        if lname == "mrk":
            mtype = (el.get("mtype") or "").lower()
            if mtype in ("x-sdl-deleted", "x-sdl-comment"):
                return
        if lname in ("ph", "bpt", "ept", "it", "x", "bx", "ex"):
            return

        if el.text:
            runs.append((el, "text"))
        for child in el:
            walk(child)
            if child.tail:
                runs.append((child, "tail"))

    walk(node)
    return runs


def _build_normalized_char_map(
    runs: List[Tuple[etree._Element, str]],
) -> Tuple[str, List[_CharLoc]]:
    """
    Rebuild the exact normalized visible text produced by _extract_clean_text()
    (collapsing runs of [\\r\\n\\t]+ to a single space) while recording the source
    (run_idx, raw_start, raw_end) for every character.
    """
    chars: List[str] = []
    locs: List[_CharLoc] = []
    in_ws_collapse = False

    for run_idx, (el, attr) in enumerate(runs):
        raw_str: str = getattr(el, attr) or ""
        for pos, ch in enumerate(raw_str):
            if ch in ("\r", "\n", "\t"):
                if in_ws_collapse:
                    prev = locs[-1]
                    if prev.run_idx == run_idx and not prev.cross_run:
                        prev.raw_end = pos + 1
                    else:
                        prev.cross_run = True
                else:
                    chars.append(" ")
                    locs.append(_CharLoc(run_idx=run_idx, raw_start=pos, raw_end=pos + 1, cross_run=False))
                    in_ws_collapse = True
            else:
                in_ws_collapse = False
                chars.append(ch)
                locs.append(_CharLoc(run_idx=run_idx, raw_start=pos, raw_end=pos + 1, cross_run=False))

    return "".join(chars), locs


def _apply_text_to_target_node(
    node: etree._Element,
    old_visible: str,
    new_text: str,
) -> Tuple[bool, Optional[str]]:
    """
    Positional, verified XML target updater:
    1. Rebuilds visible text from XML runs in exact parser order and checks staleness against old_visible.
    2. Maps each changed span (via SequenceMatcher opcodes) directly to its exact run and character offset.
       Refuses any edit that crosses an inline tag boundary rather than guessing.
    3. Re-extracts the segment with _extract_clean_text() to verify exact match; rolls back on any mismatch.
    Returns (applied_ok, skip_reason_or_none).
    """
    runs = _collect_visible_runs(node)
    rebuilt_visible, char_map = _build_normalized_char_map(runs)

    # Staleness check: refuse if the file's actual text differs from what the reviewer saw
    if rebuilt_visible != old_visible:
        return False, "stale"

    # No-op edit
    if old_visible == new_text:
        return True, None

    children = list(node)

    # Fast path: plain text segment with no inline child tags
    if not children:
        orig_text = node.text
        node.text = new_text
        if _extract_clean_text(node) != new_text:
            node.text = orig_text
            return False, "verification mismatch"
        return True, None

    # Segment has inline tags: compute exact diff opcodes and map each edit to a single run
    matcher = difflib.SequenceMatcher(None, old_visible, new_text, autojunk=False)
    # Patches per run_idx: (raw_start, raw_end, replacement_text)
    patches_by_run: Dict[int, List[Tuple[int, int, str]]] = {}

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        replacement = new_text[j1:j2]

        if tag in ("replace", "delete"):
            span_locs = char_map[i1:i2]
            if not span_locs:
                return False, "unmapped span"
            if any(loc.cross_run for loc in span_locs):
                return False, "crosses inline tag"
            run_ids = {loc.run_idx for loc in span_locs}
            if len(run_ids) != 1:
                return False, "crosses inline tag"
            r_idx = span_locs[0].run_idx
            raw_start = span_locs[0].raw_start
            raw_end = span_locs[-1].raw_end
            patches_by_run.setdefault(r_idx, []).append((raw_start, raw_end, replacement))

        elif tag == "insert":
            if i1 > 0:
                prev_loc = char_map[i1 - 1]
                if prev_loc.cross_run:
                    return False, "crosses inline tag"
                r_idx = prev_loc.run_idx
                raw_pos = prev_loc.raw_end
                patches_by_run.setdefault(r_idx, []).append((raw_pos, raw_pos, replacement))
            elif len(char_map) > 0:
                first_loc = char_map[0]
                if first_loc.cross_run:
                    return False, "crosses inline tag"
                r_idx = first_loc.run_idx
                raw_pos = first_loc.raw_start
                patches_by_run.setdefault(r_idx, []).append((raw_pos, raw_pos, replacement))
            else:
                return False, "empty segment with inline tags"

    if not patches_by_run:
        return True, None

    # Snapshot every affected run so we can roll back cleanly if verification fails
    snapshots: List[Tuple[etree._Element, str, Optional[str]]] = []
    for r_idx in patches_by_run:
        el, attr = runs[r_idx]
        snapshots.append((el, attr, getattr(el, attr)))

    try:
        for r_idx, patch_list in patches_by_run.items():
            el, attr = runs[r_idx]
            cur_str: str = getattr(el, attr) or ""
            # Apply patches from right to left so earlier offsets remain valid
            for raw_start, raw_end, rep in sorted(patch_list, key=lambda p: (p[0], p[1]), reverse=True):
                cur_str = cur_str[:raw_start] + rep + cur_str[raw_end:]
            setattr(el, attr, cur_str)

        # Mandatory round-trip verification using the parser's own extractor
        if _extract_clean_text(node) != new_text:
            for el, attr, orig_val in snapshots:
                setattr(el, attr, orig_val)
            return False, "verification mismatch"
    except Exception:
        for el, attr, orig_val in snapshots:
            setattr(el, attr, orig_val)
        return False, "update error"

    return True, None


def update_xliff_bytes(
    raw_xml: bytes,
    changes: Dict[str, Tuple[str, str]],
) -> Tuple[bytes, int, List[str]]:
    """
    Apply staged target changes to an .sdlxliff / .xliff byte stream.
    `changes` maps seg_id -> (old_visible_target, new_target).
    Refuses to export damaged/truncated XML that would require recovery mode.
    Returns (updated_xml_bytes, applied_count, skipped_seg_details).
    """
    strict_parser = etree.XMLParser(
        recover=False,
        resolve_entities=False,
        no_network=True,
        remove_blank_text=False,
        huge_tree=True,
    )
    try:
        root = etree.fromstring(raw_xml, parser=strict_parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError(
            f"Refusing to export damaged or truncated XML (syntax error at line {exc.lineno}): {exc}. "
            "Re-serialising a repaired file could silently drop patent text."
        ) from exc

    if root is None:
        raise ValueError("Unable to parse original XLIFF XML.")

    applied = 0
    skipped: List[str] = []
    handled: set[str] = set()

    def _process_node(seg_key: str, target_node: etree._Element, old_vis: str, new_txt: str) -> None:
        nonlocal applied
        ok, reason = _apply_text_to_target_node(target_node, old_vis, new_txt)
        if ok:
            applied += 1
        else:
            skipped.append(f"{seg_key} ({reason or 'skipped'})")
        handled.add(seg_key)

    # 1. SDLXLIFF / Trados Enterprise <target>...<mrk mtype='seg' mid='...'>
    for t_mrk in root.xpath(".//*[local-name()='target']//*[local-name()='mrk' and @mtype='seg']"):
        mid = (t_mrk.get("mid") or "").replace("_x0020_", "").strip()
        if mid in changes and mid not in handled:
            old_vis, new_txt = changes[mid]
            _process_node(mid, t_mrk, old_vis, new_txt)

    # 2. Standard XLIFF 1.2 fallback (<trans-unit id='...'><target>)
    remaining = {k: v for k, v in changes.items() if k not in handled}
    if remaining:
        for tu in root.xpath(".//*[local-name()='trans-unit']"):
            tid = (tu.get("id") or "").strip()
            if tid in remaining and tid not in handled:
                tgt_els = tu.xpath("./*[local-name()='target']")
                if tgt_els:
                    old_vis, new_txt = remaining[tid]
                    _process_node(tid, tgt_els[0], old_vis, new_txt)

    # 3. XLIFF 2.0 fallback (<unit><segment id='...'><target>)
    remaining = {k: v for k, v in changes.items() if k not in handled}
    if remaining:
        for seg_el in root.xpath(".//*[local-name()='unit']/*[local-name()='segment']"):
            sid = (seg_el.get("id") or "").strip()
            if sid in remaining and sid not in handled:
                tgt_els = seg_el.xpath("./*[local-name()='target']")
                if tgt_els:
                    old_vis, new_txt = remaining[sid]
                    _process_node(sid, tgt_els[0], old_vis, new_txt)

    # Report any requested segment IDs that were not found in the file at all
    for missing_id in changes:
        if missing_id not in handled:
            skipped.append(f"{missing_id} (segment not found)")

    updated_bytes = etree.tostring(root, encoding="utf-8", xml_declaration=True)
    return updated_bytes, applied, skipped


def _append_qa_suffix(fname: str) -> str:
    """Append '_QA' before the file extension (e.g. file.sdlxliff -> file_QA.sdlxliff) without overwriting original."""
    if "." in fname:
        stem, ext = fname.rsplit(".", 1)
        if stem.endswith("_QA"):
            return f"{stem}.{ext}"
        return f"{stem}_QA.{ext}"
    return f"{fname}_QA.sdlxliff"


def build_updated_xliff_package(
    original_files: Dict[str, bytes],
    edits_by_file: Dict[str, Dict[str, Tuple[str, str]]],
) -> Tuple[bytes, str, str, int, List[str]]:
    """
    Build completed '_QA' .sdlxliff/.xliff file(s) with all staged edits applied (or clean original
    copy with '_QA' suffix if 0 edits were staged). Returns a .zip if multiple files were loaded.
    Returns (content_bytes, media_type, download_filename, total_applied, all_skipped).
    """
    outputs: Dict[str, bytes] = {}
    total_applied = 0
    all_skipped: List[str] = []

    for fname, orig_bytes in original_files.items():
        file_changes = edits_by_file.get(fname) or {}
        if file_changes:
            upd_bytes, cnt, skipped = update_xliff_bytes(orig_bytes, file_changes)
            total_applied += cnt
            all_skipped.extend([f"{fname}#{s}" for s in skipped])
            outputs[_append_qa_suffix(fname)] = upd_bytes
        else:
            # Still validate strict XML before handing back a _QA file
            strict_parser = etree.XMLParser(recover=False, resolve_entities=False, no_network=True, huge_tree=True)
            try:
                etree.fromstring(orig_bytes, parser=strict_parser)
            except etree.XMLSyntaxError as exc:
                raise ValueError(
                    f"Refusing to export damaged or truncated XML '{fname}' (syntax error at line {exc.lineno})."
                ) from exc
            outputs[_append_qa_suffix(fname)] = orig_bytes

    if len(outputs) == 1:
        out_name, data = next(iter(outputs.items()))
        return data, "application/xml", out_name, total_applied, all_skipped

    # Multiple files -> zip package containing each *_QA.sdlxliff
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for out_name, data in outputs.items():
            zf.writestr(out_name, data)
    return buf.getvalue(), "application/zip", "QA_Completed_XLIFFs.zip", total_applied, all_skipped
