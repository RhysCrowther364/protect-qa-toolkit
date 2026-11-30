from __future__ import annotations

import io
import zipfile
from typing import Dict, List, Tuple
from lxml import etree


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if "}" in tag else tag


def _apply_text_to_target_node(node: etree._Element, old_visible: str, new_text: str) -> bool:
    """
    Safely update a target <mrk mtype='seg'> or <target> element without corrupting XML or inline tags.
    - Case 1 (Plain text, no child elements): replace node.text directly.
    - Case 2 (Has inline tags like <g>, <x/>, <ph/>): attempt surgical substring replacement
      inside individual .text / .tail runs if only a localized span changed.
    Returns True if updated, False if skipped to protect complex inline tags.
    """
    children = list(node)
    if not children:
        node.text = new_text
        return True

    # Find minimal differing span between old_visible and new_text
    if old_visible and old_visible != new_text:
        # Compute common prefix & suffix
        p = 0
        max_p = min(len(old_visible), len(new_text))
        while p < max_p and old_visible[p] == new_text[p]:
            p += 1
        s = 0
        max_s = min(len(old_visible) - p, len(new_text) - p)
        while s < max_s and old_visible[len(old_visible) - 1 - s] == new_text[len(new_text) - 1 - s]:
            s += 1

        old_sub = old_visible[p : len(old_visible) - s]
        new_sub = new_text[p : len(new_text) - s]

        if old_sub:
            # Try replacing inside a single text/tail run so all inline tags remain 100% untouched
            def walk_replace(el: etree._Element) -> bool:
                lname = _local_name(el.tag)
                if lname == "mrk" and (el.get("mtype") or "").lower() in ("x-sdl-deleted", "x-sdl-comment"):
                    return False
                if el.text and old_sub in el.text:
                    el.text = el.text.replace(old_sub, new_sub, 1)
                    return True
                for ch in el:
                    if walk_replace(ch):
                        return True
                    if ch.tail and old_sub in ch.tail:
                        ch.tail = ch.tail.replace(old_sub, new_sub, 1)
                        return True
                return False

            if walk_replace(node):
                return True

    # If the node only wraps a single formatting <g> with no nested children, update its text
    if len(children) == 1 and _local_name(children[0].tag) == "g" and len(list(children[0])) == 0:
        children[0].text = new_text
        return True

    return False


def update_xliff_bytes(
    raw_xml: bytes,
    changes: Dict[str, Tuple[str, str]],
) -> Tuple[bytes, int, List[str]]:
    """
    Apply staged target changes to an .sdlxliff / .xliff byte stream.
    `changes` maps seg_id -> (old_visible_target, new_target).
    Returns (updated_xml_bytes, applied_count, skipped_seg_ids).
    """
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True, remove_blank_text=False)
    root = etree.fromstring(raw_xml, parser=parser)
    if root is None:
        raise ValueError("Unable to parse original XLIFF XML.")

    applied = 0
    skipped: List[str] = []
    handled: set[str] = set()

    # 1. SDLXLIFF / Trados Enterprise <target>...<mrk mtype='seg' mid='...'>
    for t_mrk in root.xpath(".//*[local-name()='target']//*[local-name()='mrk' and @mtype='seg']"):
        mid = (t_mrk.get("mid") or "").replace("_x0020_", "").strip()
        if mid in changes and mid not in handled:
            old_vis, new_txt = changes[mid]
            if _apply_text_to_target_node(t_mrk, old_vis, new_txt):
                applied += 1
            else:
                skipped.append(mid)
            handled.add(mid)

    # 2. Standard XLIFF 1.2 fallback (<trans-unit id='...'><target>)
    remaining = {k: v for k, v in changes.items() if k not in handled}
    if remaining:
        for tu in root.xpath(".//*[local-name()='trans-unit']"):
            tid = (tu.get("id") or "").strip()
            if tid in remaining and tid not in handled:
                tgt_els = tu.xpath("./*[local-name()='target']")
                if tgt_els:
                    old_vis, new_txt = remaining[tid]
                    if _apply_text_to_target_node(tgt_els[0], old_vis, new_txt):
                        applied += 1
                    else:
                        skipped.append(tid)
                    handled.add(tid)

    # 3. XLIFF 2.0 fallback (<unit><segment id='...'><target>)
    remaining = {k: v for k, v in changes.items() if k not in handled}
    if remaining:
        for seg_el in root.xpath(".//*[local-name()='unit']/*[local-name()='segment']"):
            sid = (seg_el.get("id") or "").strip()
            if sid in remaining and sid not in handled:
                tgt_els = seg_el.xpath("./*[local-name()='target']")
                if tgt_els:
                    old_vis, new_txt = remaining[sid]
                    if _apply_text_to_target_node(tgt_els[0], old_vis, new_txt):
                        applied += 1
                    else:
                        skipped.append(sid)
                    handled.add(sid)

    updated_bytes = etree.tostring(root, encoding="utf-8", xml_declaration=True)
    return updated_bytes, applied, skipped


def build_updated_xliff_package(
    original_files: Dict[str, bytes],
    edits_by_file: Dict[str, Dict[str, Tuple[str, str]]],
) -> Tuple[bytes, str, str, int, List[str]]:
    """
    Build either a single updated .sdlxliff/.xliff file or a .zip archive if multiple files were modified.
    Returns (content_bytes, media_type, download_filename, total_applied, all_skipped).
    """
    modified_outputs: Dict[str, bytes] = {}
    total_applied = 0
    all_skipped: List[str] = []

    for fname, file_changes in edits_by_file.items():
        if not file_changes or fname not in original_files:
            continue
        upd_bytes, cnt, skipped = update_xliff_bytes(original_files[fname], file_changes)
        total_applied += cnt
        all_skipped.extend([f"{fname}#{s}" for s in skipped])

        if "." in fname:
            stem, ext = fname.rsplit(".", 1)
            out_name = f"{stem}_QA_Updated.{ext}"
        else:
            out_name = f"{fname}_QA_Updated.sdlxliff"
        modified_outputs[out_name] = upd_bytes

    if len(modified_outputs) == 1:
        out_name, data = next(iter(modified_outputs.items()))
        return data, "application/xml", out_name, total_applied, all_skipped

    # Multiple modified files -> zip package
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for out_name, data in modified_outputs.items():
            zf.writestr(out_name, data)
    return buf.getvalue(), "application/zip", "QA_Updated_XLIFFs.zip", total_applied, all_skipped
