# Technical Walkthrough & Engineering Assessment Guide (For Max Chen)

**Project:** Protect Translation Quality Assessment Toolkit (`qa-toolkit-web`)  
**Stack:** Python 3.14 · FastAPI · `lxml` · `regex` (Full Unicode) · `openpyxl` · Vanilla JS SPA  
**Purpose:** Provide a transparent, code-level breakdown of how the Python web toolkit works, how it maps to the original Excel VBA toolkit (`BET_SDLxliffToolkit_Ver.202606.xlam`), and where we'd welcome your engineering feedback.

---

## 1. Design Continuity & VBA-to-Python Module Mapping

The web toolkit directly preserves your core architectural insight from the VBA tool — **2-stage QA (100% local deterministic Pass 1 → minimal-context Pass 2 AI triage)** — while migrating off Excel VBA/Trados Studio desktop onto a **Trados Enterprise** web architecture that meets EnTech AI Governance requirements.

| Original VBA Module(s) | New Python Module | What Changed & Why |
| :--- | :--- | :--- |
| `V_Load.bas` (`MSXML` XPath) | `backend/xliff_parser.py` | Replaced 5-level hardcoded `<g>` XPath and regex XML stripping with `lxml.etree` DOM traversal. Handles arbitrary `<g>` depth, `sdl:seg-defs` (`conf`/`locked`), tracked changes (`x-sdl-deleted`/`x-sdl-added`), and standard XLIFF 1.2/2.0. Processed **100% in RAM**. |
| `VMod_Basic.bas`, `Compare_Diff.bas` | `backend/qa_engine.py` (`basic`) | Replaced $O(N^2)$ nested array loop with $O(N)$ hash-map grouping. Uses Unicode `\p{L}` (no CJK/ASCII-only filter) and assigns linked `group_id`s (`INC-T-001`, `INC-S-001`) so reviewers can pick a **Master Translation** for an entire inconsistency group. |
| `VMod_TermVerify.bas`, `V_Sort.bas`, `V_Import.bas` | `backend/xliff_parser.py` + `qa_engine.py` (`term_verify`) | Uploads `.xlsx`/`.csv`/`.tsv` Term Lists, auto-sorts non-regex longest-first, and runs Unicode boundary-aware literal/regex occurrence checks. |
| `VMod_Content_AllCap.bas`, `Camel`, `Num`, `NumLetter`, `NumSymbol`, `Symbol` | `backend/qa_engine.py` + `backend/locale_rules.py` + `backend/rte_knowledge.py` | Upgraded from `VBScript.RegExp` to Python `regex` (`\p{L}`, `\p{Lu}`, `\p{Ll}`). Added **Abbreviations** (`(lsnr)`, `Fig.`, `e.g.`, `wt.%`), European locale rules (decimals, subscripts, ordinals, range words, symbols), patent/standard dot protection (`EP 24 171 806.3`, `G.720.1`), ALL-CAPS heading noise filtering, and **111 reviewed RTE equivalents across 22 languages**. |
| `VMod_CheckList.bas`, `Func_NestedBracketPairs.bas` | `backend/qa_engine.py` (`checklist`) | Added European quotes/punctuation (`« »`, `„ “`, `¿ ?`, `¡ !`) alongside `()`, `[]`, `{}`, `（）`, `【】`, length ratio (non-CJK), duplicate/mixed punctuation, and duplicate whitespace with deterministic local fixes. |
| `AImod_Gemini2Pass.bas` (1 call/row) | `backend/sanitizer.py` + `backend/pass2_service.py` | Replaced 1-call-per-row with **deduplication + 25-item concurrent batching + ±75c context windows + client/patent scrubbing + local `["old","new"]` patch stitching**, cutting tokens by **~75–80%**. Hard-blocks **DCT** jobs (`HTTP 403`). Captures exact Gemini `usageMetadata` to `usage_log.csv`. |
| `VExportMod.bas` | `backend/exporter.py` | Generates RWS-branded `.xlsx` report with a `Summary & Governance` cover sheet + clean category tabs (`Basic`, `ALL CAPS`, `Abbreviations`, `Numeric`, etc.). |
| `Trados_Studio.bas` (`SendKeys` + `AccessVBOM`) | `backend/xliff_updater.py` + Inline UI Editor | Retired Windows Registry edits (`VBAWarnings=1`, `AccessVBOM=1`) and Trados Studio `SendKeys`. Replaced with **inline Target editing**, **multi-category confirmation**, **Copy for TE**, and **tag-preserving Updated `.sdlxliff` export** for Trados Enterprise. |
| `AImod_DeepSeek2Pass.bas`, `Register.bas`, `CheckVersion.bas` | *(Retired)* | Removed hardcoded personal keys, DeepSeek, `.lic` licensing, and WeCom update checks. Keys are loaded exclusively via gitignored `.env` / environment variables (or future Entra ID). |

---

## 2. Step-by-Step Execution Flow

### Stage 1 — In-Memory XLIFF Parsing (`backend/xliff_parser.py`)
1. Uploaded `.sdlxliff` / `.xliff` bytes are kept strictly in RAM (`_RUN_FILES[run_id]`, bounded to 20 recent sessions; nothing is written to disk).
2. `parse_xliff_bytes()` extracts `<file source-language target-language>`, maps `sdl:seg-defs/sdl:seg` metadata (`id`, `conf`, `locked`), and walks each `<mrk mtype="seg">` DOM tree:
   - Skips `<mrk mtype="x-sdl-deleted">` and `<mrk mtype="x-sdl-comment">`.
   - Unwraps `<mrk mtype="x-sdl-added">` and `<g>` formatting wrappers cleanly.
   - Ignores placeholder tags (`<x/>`, `<ph/>`, `<bpt/>`, `<ept/>`) without corrupting XML entities.

### Stage 2 — Pass 1 Local Rule Engine (`backend/qa_engine.py`, `locale_rules.py`, `rte_knowledge.py`)
Runs 100% locally in milliseconds across 11 selectable categories, applying three false-positive reduction layers **before** Pass 2 is ever considered:
1. **European & Patent Locale Normalization (`locale_rules.py`):**
   - **Decimals & Thousands:** `1,250.50` ↔ `1.250,50` / `1 250,50`; leading zeros `.05` ↔ `0,05` (without stripping significant trailing zeros).
   - **Subscripts & Superscripts:** `H₂O` ↔ `H2O`, `CO₂` ↔ `CO2`, `cm³` ↔ `cm3`, `10⁻⁵` ↔ `10-5`.
   - **Ordinals & Small Numbers (0–12):** `1st`/`2nd`/`3rd` ↔ `1.`/`1er`/`1re`/`1º`/`erste`/`premier`; spelled integers `0–12` across EN/DE/FR/ES/IT/PT/NL/PL.
   - **Localized Range Words:** `10–20` ↔ `10 bis 20` (DE) / `10 à 20` (FR) / `10 a 20` (ES/IT/PT) / `10 do 20` (PL) when endpoints match exactly.
   - **Visually Identical Symbols & Units:** `µ` (`U+00B5`) ↔ `μ` (`U+03BC`), `°C` ↔ `℃`, `≥` ↔ `>=`, `±` ↔ `+/-`, `×` ↔ `x` (between digits), `rpm` ↔ `U/min`/`tr/min`, `wt.%` ↔ `Gew.-%`/`% en poids`.
   - **European Acronyms & Headings:** `DNA`↔`ADN`/`DNS`, `mRNA`↔`ARNm`, `NMR`↔`RMN`, `HPLC`↔`CLHP`, `AI`↔`KI`/`IA`, plural/hyphenated compounds (`LEDs`↔`LED-Anzeige`), Roman-to-Arabic numerals (`Formula II`↔`Formel 2`), and filtering standard ALL-CAPS patent headings (`DESCRIPTION`, `CLAIMS`, `FIELD OF THE INVENTION`).
2. **Reviewed 22-Language RTE Knowledge Base (`rte_knowledge.py` + `backend/data/rte_equivalents.json`):**
   - Read-only derived snapshot of **111 reviewed patent/scientific terms & abbreviations** across 22 target languages (DE, FR, ES, IT, PL, PT, CS, BG, RO, etc.) so valid target-language equivalents are suppressed locally.
3. **High-Precision Patent Catchers (Validated on Real DE Patent Jobs):**
   - **Patent/Standard ID Dot Protection (`RE_STANDARD_ID`):** Catches decimal-comma corruption inside patent numbers (`EP 24 171 806.3` → `EP 24 171 806,3`) and standards (`G.720.1` → `G.720,1`) with **1-click Local Fixes**.
   - **Parenthesized Technical Abbreviations (`RE_PAREN_ABBREV`):** Catches case/omission errors on `(lsnr)`, `(thr)`, `(CTB)`, `(CMOS)`, while keeping title abbreviations (`Art.`, `Vol.`, `Sec.`) case-sensitive so `"prior art."` never false-triggers.
   - **Deterministic Local Fixes:** Generates safe, 0-token local suggestions for 1-to-1 numeric swaps, dropped reference-numeral suffixes (`10`→`10a`), CamelCase/ALL-CAPS casing fixes (`sei`→`SEI`, `Lsnr`→`lsnr`), patent-ID commas, duplicate punctuation, and extra spaces.

### Stage 3 — Governance Gate, Scrubber & Token-Optimized Pass 2 (`sanitizer.py` + `pass2_service.py`)
1. **Hard Policy Gate:**
   - **DCT** jobs are hard-blocked in the UI **and** return `HTTP 403 Forbidden` from `/api/pass2/{run_id}` and `/api/pass2-stream/{run_id}`.
   - **PCT** jobs pass only the 7 token-check categories (`ALL CAPS`, `Abbreviations`, `CamelCase`, `Numeric`, `Alphanumeric`, `Numeric Symbols`, `Symbols`) to Pass 2.
2. **Zero-Provenance & Client Scrubbing (`sanitizer.py`):**
   - Strips `fileName`, paths, original `seg_id` (replaced with ephemeral batch IDs `1..N` mapped back locally), and document headers.
   - Redacts patent/application IDs (`[PAT_REF]`), company legal names (`[ORG]`), matter codes (`[MATTER_REF]`), emails (`[EMAIL]`), and URLs (`[URL]`) — unless the token itself is the exact QA hit under review.
   - Trims long patent claims to a **±75-character context window** around the flagged token.
3. **Deduplication, Concurrent Batching & Local Patching (`pass2_service.py`):**
   - Identical `(category, token, src_snippet, tgt_snippet)` hits are evaluated **once** and fanned back out locally to all matching segments.
   - Sends up to **25 unique items per API call** using minified JSON keys (`{"i","c","t","s","g"}`) and one shared compact system prompt (~80% fewer tokens than 1-call-per-row).
   - Runs up to **4 batches concurrently** (`ThreadPoolExecutor`) with automatic retry/backoff on `429`/`500`/`503`, streaming real-time progress to the browser via NDJSON (`/api/pass2-stream/{run_id}`).
   - **Hallucination-Safe Local Patching:** On genuine errors (`"j":"err"`), Gemini returns only a minimal `["old","new"]` patch (~6 tokens) and omits it on false positives. `_apply_local_patch()` verifies `"old"` literally exists in the original target segment before stitching it locally into the full Trados Enterprise segment.
4. **Exact Token Telemetry (`usage_log.csv`):**
   - Captures Gemini's real `usageMetadata` (`promptTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`, `totalTokenCount`) and appends a **metadata-only** row (zero client text/filenames) to `usage_log.csv`, downloadable via `GET /api/usage-log`.

### Stage 4 — Reviewer UI & Safe XLIFF Update (`frontend/` + `xliff_updater.py`)
- **Full-Screen Workspace:** Setup sidebar auto-minimizes after upload; **Hide AI False Positives** filters out AI-confirmed FPs in one click.
- **Direct Editing & Multi-Category Handling:** Reviewers can edit any target segment inline (`✏️ Edit`), copy a suggestion into the editor (`← To Target`), apply a **Group Master** across inconsistent segments, or click **✓ Apply to XLIFF**. If a segment is flagged in multiple categories, a modal surfaces all active hits on that segment together before marking fixed.
- **Restorable Archive:** Fixed items move to **✓ Reviewed** and can be restored anytime.
- **Tag-Preserving `.sdlxliff` Export (`xliff_updater.py`):** Plain-text segments replace `.text` directly; inline-tagged segments (`<g>`, `<x/>`) use surgical text-run diffing to preserve inline tags intact (and safely skip + report any segment with complex un-patchable tags).

---

## 3. Running Locally & Configuration

```powershell
cd qa-toolkit-web
pip install -r requirements.txt
# Optional: copy .env.example to .env and set QA_AI_ENABLED=true + QA_AI_API_KEY + QA_AI_MODEL
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
- Open `http://127.0.0.1:8000`.
- Click **🔄 Models** (`POST /api/models`) to dynamically list all `generateContent`-capable Gemini models available to the active key.

---

## 4. Specific Questions for Max's Engineering Assessment

1. **CJK Parity (CN / JP / KR):** Since the current Pass 1 rules were expanded heavily for European languages, which CJK-specific rules from the original VBA tool (e.g., full-width vs. half-width punctuation, CJK spacing, or commented-out `VMod_CheckList` rules) should we port into `locale_rules.py` so China & Japan teams get full parity?
2. **Pass 2 Prompt Calibration:** Does our compact batched prompt (`COMPACT_SYSTEM_PROMPT` in `backend/pass2_service.py` — 25 items/batch, distinguishing valid localized acronyms like `DNA→ADN` from mistranslations like `AID→HILFE`) match the accuracy you achieved with single-row prompts in `AImod_Gemini2Pass.bas`, or should we tune batch size / confidence thresholds?
3. **SDLXLIFF Edge Cases:** Are there any Trados Enterprise `.sdlxliff` structures (e.g., tracked changes, comments, locked sub-segments, or `<mrk>` nesting patterns) you encountered in China production that we should add unit tests for in `xliff_parser.py` / `xliff_updater.py`?
4. **Legacy Batch Utilities (`TermRep`, `ActionsMod`):** In Trados Enterprise workflows, is there still a need to port batch Term Replace or Segment Status/Lock actions, or should this tool stay focused strictly on **QA Verification + Inline Fix + Updated XLIFF Export**?
