from __future__ import annotations

import io
import zipfile
from urllib.parse import unquote

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.exporter import build_excel_report
from backend.main import app, content_disposition
from backend.pass2_service import _apply_local_patch
from backend.sanitizer import scrub_sensitive_refs
from backend.xliff_parser import parse_xliff_bytes_detailed
from backend.xliff_updater import build_updated_xliff_package, update_xliff_bytes


SAMPLE_COMPLEX_SDLXLIFF = """<?xml version="1.0" encoding="utf-8"?>
<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0" version="1.2">
  <file original="test.docx" source-language="en-GB" target-language="es-MX" datatype="x-sdlfilterframework2">
    <body>
      <!-- Empty structural trans-unit (no seg-source, no visible text) -->
      <trans-unit id="struct-1" translate="no">
        <source><x id="1"/></source>
      </trans-unit>
      <trans-unit id="struct-2" translate="no">
        <source>   </source>
        <target></target>
      </trans-unit>

      <!-- SEG 11: single <g> tag with trailing text outside <g> (used to duplicate text) -->
      <trans-unit id="tu-11">
        <source>More specifically, certain compounds 2-oxo-1</source>
        <seg-source><mrk mtype="seg" mid="11"><g id="1">More specifically, certain compounds </g>2-oxo-1</mrk></seg-source>
        <target><mrk mtype="seg" mid="11"><g id="1">Más específicamente, ciertas realizaciones </g>2-oxo-1</mrk></target>
        <sdl:seg-defs><sdl:seg id="11" conf="Translated"/></sdl:seg-defs>
      </trans-unit>

      <!-- SEG 239: repeated letter 'a' earlier in segment before (I-aa) -->
      <trans-unit id="tu-239">
        <source>Embodiments of formula (I-Aa)</source>
        <seg-source><mrk mtype="seg" mid="239">Embodiments of <g id="2">formula (I-Aa)</g></mrk></seg-source>
        <target><mrk mtype="seg" mid="239">realizaciones de <g id="2">fórmula (I-aa)</g></mrk></target>
        <sdl:seg-defs><sdl:seg id="239" conf="Translated"/></sdl:seg-defs>
      </trans-unit>

      <!-- SEG 646: edit crossing an inline tag boundary -->
      <trans-unit id="tu-646">
        <source>The compound ABC is active.</source>
        <seg-source><mrk mtype="seg" mid="646">The <g id="3">compound</g> ABC is active.</mrk></seg-source>
        <target><mrk mtype="seg" mid="646">El <g id="3">compuesto</g> ABC es activo.</mrk></target>
        <sdl:seg-defs><sdl:seg id="646" conf="Translated"/></sdl:seg-defs>
      </trans-unit>

      <!-- SEG 700: multi-spot edit separated by an inline <g> tag -->
      <trans-unit id="tu-700">
        <source>First alpha then beta end.</source>
        <seg-source><mrk mtype="seg" mid="700">First <g id="4">middle</g> end.</mrk></seg-source>
        <target><mrk mtype="seg" mid="700">Primero <g id="4">medio</g> fin.</mrk></target>
        <sdl:seg-defs><sdl:seg id="700" conf="Translated"/></sdl:seg-defs>
      </trans-unit>

      <!-- SEG 800: raw newline/tab inside XML text run -->
      <trans-unit id="tu-800">
        <source>Line one and line two (DNA)</source>
        <seg-source><mrk mtype="seg" mid="800">Line one\n\tand line two (DNA)</mrk></seg-source>
        <target><mrk mtype="seg" mid="800">Línea uno\r\n\ty línea dos <g id="5">(DNA)</g></mrk></target>
        <sdl:seg-defs><sdl:seg id="800" conf="Translated"/></sdl:seg-defs>
      </trans-unit>

      <!-- SEG 900: plain text segment without inline tags -->
      <trans-unit id="tu-900">
        <source>Plain segment</source>
        <seg-source><mrk mtype="seg" mid="900">Plain segment</mrk></seg-source>
        <target><mrk mtype="seg" mid="900">Segmento simple</mrk></target>
        <sdl:seg-defs><sdl:seg id="900" conf="Translated"/></sdl:seg-defs>
      </trans-unit>
    </body>
  </file>
</xliff>
""".encode("utf-8")


# ---------------------------------------------------------------------------
# Change 1: Positional XLIFF export + verification + staleness + rollback
# ---------------------------------------------------------------------------
def test_xliff_export_positional_mid_word_and_append():
    changes = {
        # SEG 239: changing 'a' -> 'A' in '(I-aa)' must NOT touch 'realizaciones'
        "239": ("realizaciones de fórmula (I-aa)", "realizaciones de fórmula (I-Aa)"),
        # SEG 11: appending text at end must NOT duplicate text inside <g>
        "11": ("Más específicamente, ciertas realizaciones 2-oxo-1", "Más específicamente, ciertas realizaciones 2-oxo-1."),
    }
    updated, applied, skipped = update_xliff_bytes(SAMPLE_COMPLEX_SDLXLIFF, changes)
    assert applied == 2
    assert skipped == []

    segs, _, _, warn, _ = parse_xliff_bytes_detailed("test.sdlxliff", updated)
    assert warn is None
    by_id = {s.seg_id: s.target for s in segs}
    assert by_id["239"] == "realizaciones de fórmula (I-Aa)"
    assert by_id["11"] == "Más específicamente, ciertas realizaciones 2-oxo-1."


def test_xliff_export_refuses_cross_tag_edit():
    # Replacing 'compuesto ABC' with 'XYZ' spans directly across </g> with no boundary preserved
    changes = {
        "646": ("El compuesto ABC es activo.", "El XYZ es activo."),
    }
    updated, applied, skipped = update_xliff_bytes(SAMPLE_COMPLEX_SDLXLIFF, changes)
    assert applied == 0
    assert len(skipped) == 1
    assert "646" in skipped[0] and "crosses inline tag" in skipped[0]

    segs, _, _, _, _ = parse_xliff_bytes_detailed("test.sdlxliff", updated)
    by_id = {s.seg_id: s.target for s in segs}
    assert by_id["646"] == "El compuesto ABC es activo."


def test_xliff_export_refuses_stale_edits_plain_and_tagged():
    changes = {
        "239": ("WRONG OLD TEXT", "realizaciones de fórmula (I-Aa)"),
        "900": ("WRONG PLAIN TEXT", "Segmento actualizado"),
    }
    updated, applied, skipped = update_xliff_bytes(SAMPLE_COMPLEX_SDLXLIFF, changes)
    assert applied == 0
    assert len(skipped) == 2
    assert all("stale" in s for s in skipped)

    segs, _, _, _, _ = parse_xliff_bytes_detailed("test.sdlxliff", updated)
    by_id = {s.seg_id: s.target for s in segs}
    assert by_id["239"] == "realizaciones de fórmula (I-aa)"
    assert by_id["900"] == "Segmento simple"


def test_xliff_export_multi_spot_edits_around_inline_tag():
    # Edit both before and after <g id="4">medio</g> without crossing the tag
    changes = {
        "700": ("Primero medio fin.", "Primer medio final."),
    }
    updated, applied, skipped = update_xliff_bytes(SAMPLE_COMPLEX_SDLXLIFF, changes)
    assert applied == 1
    assert skipped == []

    segs, _, _, _, _ = parse_xliff_bytes_detailed("test.sdlxliff", updated)
    by_id = {s.seg_id: s.target for s in segs}
    assert by_id["700"] == "Primer medio final."


def test_xliff_export_handles_raw_newlines_without_false_stale():
    segs, _, _, _, _ = parse_xliff_bytes_detailed("test.sdlxliff", SAMPLE_COMPLEX_SDLXLIFF)
    by_id = {s.seg_id: s.target for s in segs}
    old_800 = by_id["800"]
    assert old_800 == "Línea uno y línea dos (DNA)"

    new_800 = "Línea uno y línea dos (ADN)"
    updated, applied, skipped = update_xliff_bytes(SAMPLE_COMPLEX_SDLXLIFF, {"800": (old_800, new_800)})
    assert applied == 1
    assert skipped == []

    segs2, _, _, _, _ = parse_xliff_bytes_detailed("test.sdlxliff", updated)
    by_id2 = {s.seg_id: s.target for s in segs2}
    assert by_id2["800"] == "Línea uno y línea dos (ADN)"


# ---------------------------------------------------------------------------
# Change 2: Parser drops empty structural units + warns on damaged XML
# ---------------------------------------------------------------------------
def test_parser_drops_empty_structural_trans_units():
    segs, src_lang, tgt_lang, warn, skipped = parse_xliff_bytes_detailed("test.sdlxliff", SAMPLE_COMPLEX_SDLXLIFF)
    assert warn is None
    assert src_lang == "en-GB"
    assert tgt_lang == "es-MX"
    assert skipped == 2
    assert len(segs) == 6
    assert {s.seg_id for s in segs} == {"11", "239", "646", "700", "800", "900"}


def test_parser_warns_on_truncated_xml_and_updater_refuses_export():
    truncated = SAMPLE_COMPLEX_SDLXLIFF[: int(len(SAMPLE_COMPLEX_SDLXLIFF) * 0.75)]
    segs, _, _, warn, _ = parse_xliff_bytes_detailed("broken.sdlxliff", truncated)
    assert warn is not None
    assert "recovery mode" in warn.lower()
    assert "line" in warn.lower()
    assert len(segs) > 0

    with pytest.raises(ValueError, match="damaged or truncated XML"):
        update_xliff_bytes(truncated, {"11": ("a", "b")})

    with pytest.raises(ValueError, match="damaged or truncated XML"):
        build_updated_xliff_package({"broken.sdlxliff": truncated}, {})


def test_parser_and_updater_accept_large_embedded_base64_huge_tree():
    # Embed an 11 MB base64 <internal-file> in <header> (> lxml's default 10 MB text node limit)
    huge_payload = "A" * 11_000_000
    header_xml = f'<header><reference><internal-file form="base64">{huge_payload}</internal-file></reference></header>'
    large_xml = SAMPLE_COMPLEX_SDLXLIFF.decode("utf-8").replace("<body>", header_xml + "\n    <body>", 1).encode("utf-8")

    segs, _, _, warn, _ = parse_xliff_bytes_detailed("large_patent.sdlxliff", large_xml)
    assert warn is None
    assert len(segs) == 6

    updated, applied, skipped = update_xliff_bytes(
        large_xml,
        {"900": ("Segmento simple", "Segmento editado")},
    )
    assert applied == 1
    assert skipped == []
    segs2, _, _, warn2, _ = parse_xliff_bytes_detailed("large_patent.sdlxliff", updated)
    assert warn2 is None
    assert {s.seg_id: s.target for s in segs2}["900"] == "Segmento editado"


# ---------------------------------------------------------------------------
# Change 3: Non-ASCII download filenames & duplicate upload rejection
# ---------------------------------------------------------------------------
def test_rfc6266_content_disposition_non_ascii():
    for name in ("Wniosek_łódź.sdlxliff", "专利_QA.sdlxliff", "Patente_ñ.xlsx"):
        hdr = content_disposition(name)
        # Must be pure ASCII / Latin-1 encodable for HTTP headers
        hdr.encode("latin-1")
        assert "filename*=UTF-8''" in hdr
        encoded_part = hdr.split("filename*=UTF-8''", 1)[1]
        assert unquote(encoded_part) == name


def test_api_non_ascii_exports_and_duplicate_upload_rejection():
    client = TestClient(app)

    # 1. Duplicate filenames must be rejected with 400
    dup_resp = client.post(
        "/api/analyze",
        files=[
            ("files", ("2044832.docx_1.sdlxliff", SAMPLE_COMPLEX_SDLXLIFF, "application/xml")),
            ("files", ("2044832.docx_1.sdlxliff", SAMPLE_COMPLEX_SDLXLIFF, "application/xml")),
        ],
        data={"job_type": "DCT"},
    )
    assert dup_resp.status_code == 400
    assert "Two uploaded files are named" in dup_resp.json()["detail"]

    # 2. Non-ASCII filename upload + Excel export + XLIFF export must all succeed (200 OK)
    fname = "专利_łódź.sdlxliff"
    ok_resp = client.post(
        "/api/analyze",
        files=[("files", (fname, SAMPLE_COMPLEX_SDLXLIFF, "application/xml"))],
        data={"job_type": "DCT"},
    )
    assert ok_resp.status_code == 200
    run_id = ok_resp.json()["run_id"]

    xlsx_resp = client.get(f"/api/export/{run_id}")
    assert xlsx_resp.status_code == 200
    assert "filename*=UTF-8''" in xlsx_resp.headers["content-disposition"]

    xliff_resp = client.post(
        f"/api/export-xliff/{run_id}",
        json={"edits": [{"file_name": fname, "seg_id": "900", "old_target": "Segmento simple", "new_target": "Segmento editado"}]},
    )
    assert xliff_resp.status_code == 200
    assert xliff_resp.headers["x-applied-count"] == "1"
    assert "filename*=UTF-8''" in xliff_resp.headers["content-disposition"]

    # 3. Invalid JSON in /api/demo returns 400 instead of 500
    bad_demo = client.post("/api/demo", data={"categories": "{not-json"})
    assert bad_demo.status_code == 400


# ---------------------------------------------------------------------------
# Change 7: Scrubber redaction leak, local patch safety, Excel formula safety
# ---------------------------------------------------------------------------
def test_scrubber_does_not_leak_company_name_on_suffix_hit():
    scrubbed, labels = scrub_sensitive_refs("Assigned to Siemens AG in Munich.", {"AG"})
    assert "Siemens" not in scrubbed
    assert "[ORG]" in scrubbed
    assert "AG" in scrubbed  # Suffix kept visible for QA judgement while company name is redacted
    assert "Company / Applicant Legal Names" in labels

    # Patent number must NOT be unmasked just because "US" is a protected token
    scrubbed2, labels2 = scrub_sensitive_refs("See patent US 2024/0123456 A1 for details.", {"US"})
    assert "2024/0123456" not in scrubbed2
    assert "[PAT_REF]" in scrubbed2


def test_apply_local_patch_refuses_ambiguous_short_patches():
    assert _apply_local_patch("realizaciones de fórmula (I-aa)", ["a", "A"]) is None
    assert _apply_local_patch("realizaciones de fórmula (I-aa)", ["(I-aa)", "(I-Aa)"]) == "realizaciones de fórmula (I-Aa)"


def test_excel_formula_stored_as_plain_text_without_apostrophe_and_warning_included():
    client = TestClient(app)
    truncated = SAMPLE_COMPLEX_SDLXLIFF[: int(len(SAMPLE_COMPLEX_SDLXLIFF) * 0.75)]
    resp = client.post(
        "/api/analyze",
        files=[("files", ("damaged.sdlxliff", truncated, "application/xml"))],
        data={"job_type": "DCT", "job_ref": '=HYPERLINK("http://bad")'},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    xlsx_resp = client.get(f"/api/export/{run_id}")
    assert xlsx_resp.status_code == 200

    # Verify zero <f> formula elements exist in any worksheet XML inside the .xlsx zip
    with zipfile.ZipFile(io.BytesIO(xlsx_resp.content)) as zf:
        for member in zf.namelist():
            if member.startswith("xl/worksheets/") and member.endswith(".xml"):
                xml_text = zf.read(member).decode("utf-8")
                assert "<f>" not in xml_text and "<f " not in xml_text

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
    ws = wb["Summary & Governance"]
    job_ref_cell = None
    has_warning = False
    for r in range(1, ws.max_row + 1):
        k = ws.cell(r, 1).value
        c2 = ws.cell(r, 2)
        if k == "Job Reference":
            job_ref_cell = c2
        if k == "XML PARSE WARNING" and "recovery mode" in str(c2.value).lower():
            has_warning = True

    assert has_warning
    assert job_ref_cell is not None
    assert job_ref_cell.value == '=HYPERLINK("http://bad")'
    assert job_ref_cell.data_type == "s"


def test_api_key_settings_endpoints_never_expose_key(monkeypatch):
    import backend.main as main_mod
    import backend.keystore as ks_mod
    import backend.pass2_service as p2_mod

    store = {}
    monkeypatch.delenv("QA_AI_API_KEY", raising=False)
    monkeypatch.delenv("QA_AI_ENABLED", raising=False)
    monkeypatch.setattr(ks_mod, "get_api_key", lambda: store.get("k", ""))
    monkeypatch.setattr(ks_mod, "get_api_key_source", lambda: "keyring" if store.get("k") else "none")
    monkeypatch.setattr(ks_mod, "set_api_key", lambda v: store.__setitem__("k", v.strip()))
    monkeypatch.setattr(ks_mod, "clear_api_key", lambda: store.pop("k", None))
    monkeypatch.setattr(p2_mod, "get_api_key", lambda: store.get("k", ""))
    monkeypatch.setattr(main_mod, "get_api_key", lambda: store.get("k", ""))
    monkeypatch.setattr(main_mod, "get_api_key_source", lambda: "keyring" if store.get("k") else "none")
    monkeypatch.setattr(main_mod, "set_api_key", lambda v: store.__setitem__("k", v.strip()))
    monkeypatch.setattr(main_mod, "clear_api_key", lambda: store.pop("k", None))
    monkeypatch.setattr(main_mod, "_fetch_gemini_models", lambda k: [{"id": "gemini-4-hydrogen", "display_name": "Gemini 4 Hydrogen"}])

    client = TestClient(app)
    r0 = client.get("/api/settings/api-key")
    assert r0.status_code == 200
    assert r0.json() == {"configured": False, "source": "none"}

    r1 = client.post("/api/settings/api-key", json={"api_key": "AIza-fake-pilot-key"})
    assert r1.status_code == 200
    assert r1.json()["configured"] is True
    assert "AIza-fake-pilot-key" not in r1.text

    r2 = client.get("/api/settings/api-key")
    assert r2.status_code == 200
    assert r2.json() == {"configured": True, "source": "keyring"}
    assert "AIza-fake-pilot-key" not in r2.text

    r3 = client.delete("/api/settings/api-key")
    assert r3.status_code == 200
    assert r3.json() == {"configured": False, "source": "none"}
