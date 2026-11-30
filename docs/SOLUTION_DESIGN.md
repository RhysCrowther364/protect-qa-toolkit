# Solution Design Document: Protect Translation Quality Assessment Toolkit

**Version:** 1.0 (Governance & Architecture Baseline)  
**Target Platform:** Trados Enterprise (`.sdlxliff` / `.xliff`)  
**Audience:** Protect – Language Services, Business Excellence & Transformation (BET), EnTech / AI Governance

---

## 1. Executive Summary & Business Context

The **Protect Translation Quality Assessment (QA) Toolkit** is a local-first web application designed to automate and standardize quality assurance for patent and IP translations across **Protect – Language Services**.

It replaces the legacy China Excel VBA add-in (`BET_SDLxliffToolkit_Ver.202606.xlam`), resolving key enterprise blockers identified during technical review:
- **Security & Governance:** Eliminates hardcoded personal API keys (Gemini/DeepSeek), removes Windows Registry macro-security tampering (`VBAWarnings=1`, `AccessVBOM=1`), and introduces hard **PCT vs. DCT** AI governance controls.
- **Platform Alignment:** Built natively for **Trados Enterprise** (`.sdlxliff` / `.xliff` 1.2 & 2.0) rather than desktop Trados Studio `SendKeys` automation.
- **Global & European Language Support:** Replaces ASCII-limited `VBScript.RegExp` with Python's full Unicode `regex` engine (`\p{L}`, `\p{Lu}`, `\p{Ll}`), European locale normalization, and a 22-language reviewed patent/scientific abbreviation knowledge base.
- **Token & Cost Efficiency:** Replaces 1-call-per-row LLM requests with deduplicated, context-windowed, 25-item batched JSON calls and local patch stitching — reducing Pass 2 token consumption by **~75–80%**.

---

## 2. System Architecture & Data Flow

```mermaid
flowchart TD
    UI["Web UI (RWS 2025 Branded SPA)<br/>Upload XLIFF · PCT/DCT Gate · Inline Editor · Multi-Issue Modal"]
    API["FastAPI Backend (In-Memory Only — Zero Disk Persistence)"]
    PARSE["XLIFF Parser (lxml)<br/>Trados Enterprise .sdlxliff / XLIFF 1.2 & 2.0"]
    P1["Pass 1: 100% Local Rule Engine (regex + Unicode)<br/>11 QA Categories + European Locale Rules + RTE 22-Lang Equivalents"]
    GATE{"Job-Type Policy Gate<br/>(UI + Backend HTTP 403)"}
    DCT["DCT (Direct / Unpublished)<br/>HARD BLOCK — 100% Local Only"]
    SCRUB["Pass 2 Scrubber & Optimizer<br/>Strip fileName & seg_id · Redact [PAT_REF]/[ORG]/[EMAIL]<br/>±75-char Window · Deduplicate · Batch (25/call)"]
    AI["RWS Gemini Enterprise Plus<br/>(Zero Retention · Env/Entra ID Auth)"]
    PATCH["Local Patch Stitcher<br/>Applies verified ['old','new'] patches to full target"]
    OUT1["Tag-Preserving XLIFF Updater<br/>Download *_QA_Updated.sdlxliff"]
    OUT2["RWS-Branded Excel Report<br/>Download *_QAReport.xlsx"]

    UI --> API
    API --> PARSE --> P1 --> GATE
    GATE -- "DCT" --> DCT --> UI
    GATE -- "PCT (Eligible)" --> SCRUB --> AI --> PATCH --> UI
    UI --> OUT1
    UI --> OUT2
```

### Key Architectural Principles
1. **Local-First Processing:** All XML parsing, deterministic QA checks, terminology checks, inconsistency grouping, and safe local fixes execute 100% locally in RAM.
2. **Minimum Necessary AI Exposure:** Full patent specifications are never transmitted to any LLM. Only isolated, scrubbed token hits from Pass 1 are eligible for Pass 2 triage on **PCT** jobs.
3. **Zero Disk Persistence:** Uploaded `.sdlxliff`/`.xliff` files and optional term lists are processed strictly in memory (`_RUN_CACHE` / `_RUN_FILES`, bounded LRU) and discarded on restart.
4. **Human-in-the-Loop:** The tool never auto-commits edits back to Trados Enterprise. Reviewers inspect, edit inline, stage approved changes, and explicitly download the updated `.sdlxliff` or Excel report.

---

## 3. Functional Capabilities

### 3.1 Trados Enterprise XLIFF Parsing & Tag-Preserving Export
- **`backend/xliff_parser.py`**: Parses arbitrarily nested `<g>` elements, `<group><trans-unit>` and direct `<trans-unit>`, `sdl:seg-defs/sdl:seg` confirmation statuses and lock attributes, tracked changes (`x-sdl-deleted` / `x-sdl-added` / `x-sdl-comment`), and XLIFF 1.2/2.0 fallbacks.
- **`backend/xliff_updater.py`**: Applies staged reviewer edits back to the original `.sdlxliff` in memory. For segments containing inline formatting tags (`<g>`, `<x/>`, `<ph/>`), performs a surgical in-place substring edit inside text/tail runs to preserve 100% of inline XML tags; skips complex un-patchable segments with an explicit notification rather than risking invalid XML.

### 3.2 Pass 1 Local QA Engine (`backend/qa_engine.py`, `locale_rules.py`, `rte_knowledge.py`)

| Category | Pass 2 AI Eligible (PCT Only) | Key Rules & European / Patent Coverage |
| :--- | :---: | :--- |
| **Basic** | No (Local Only) | Untranslated segments, $O(N)$ hash-based Target & Source Inconsistency detection with linked group IDs (`INC-T-001`, `INC-S-001`). |
| **Terminology** | No (Local Only) | Source vs. target occurrence counts against uploaded `.xlsx`/`.csv` Term Lists (literal case-aware + regex `Y` mode). |
| **ALL CAPS** | Yes | Full Unicode uppercase acronyms (including accented European capitals), patent heading noise filtering (`DESCRIPTION`, `CLAIMS`, etc.), EU acronym equivalents (`DNA`↔`ADN`, `NMR`↔`RMN`, `AI`↔`KI`/`IA`), plural/hyphenated forms (`LEDs`↔`LED-Anzeige`), and Roman-to-Arabic numerals. |
| **Abbreviations** | Yes | Dotted & unit abbreviations (`e.g.`↔`z.B.`/`por ejemplo`/`par exemple`, `i.e.`↔`d.h.`/`es decir`, `Fig.`↔`Abb.`, `wt.%`↔`Gew.-%`, `rpm`↔`U/min`), case-sensitive title abbreviations (eliminating `prior art.` false positives), **parenthesized technical abbreviations** (`(lsnr)`, `(CTB)`, `(CMOS)`), and **111 reviewed RTE equivalents across 22 languages**. |
| **CamelCase** | Yes | Unicode CamelCase/PascalCase identifiers (`mRNA`, `BioPolymer`, `currPic`, `NaCl`) with automatic case-restoration local fixes. |
| **Numeric** | Yes | Locale-aware decimal/thousands normalization (`1,250.50` ↔ `1.250,50` / `1 250,50`), leading-zero normalization (`.05` ↔ `0,05`), Unicode sub/superscript digits (`H₂O` ↔ `H2O`, `cm³` ↔ `cm3`), small spelled numbers (0–12), and unambiguous 1-to-1 numeric swap local fixes. |
| **Alphanumeric** | Yes | Patent reference numerals (`10a`, `102b`), IPC/chemical codes (`C12N`, `A61K`), English↔European ordinals (`1st`↔`1.`/`1er`/`erste`), and **Patent/Standard ID dot protection** (`EP 24 171 806.3`, `G.720.1`, `IEEE 802.11` — catches comma corruption with 1-click Local Fix). |
| **Numeric Symbols** | Yes | Ranges, ratios, percentages with European spacing (`50%` ↔ `50 %`) and localized range words (`10–20` ↔ `10 bis 20` / `10 à 20` / `10 a 20`). |
| **Symbols** | Yes | Math, temperature, IP, and Greek symbols with visually identical Unicode normalization (`µ` U+00B5 ↔ `μ` U+03BC, `°C` ↔ `℃`, `≥` ↔ `>=`, `±` ↔ `+/-`, `×` ↔ `x`). |
| **Checklist** | No (Local Only) | Nested brackets & European quotation marks (`()`, `[]`, `{}`, `« »`, `„ “`, `¿ ?`, `¡ !`, `（）`, `【】`), length ratio anomalies (non-CJK), duplicate punctuation, mixed punctuation, and duplicate whitespace (with local fixes). |
| **Custom** | No (Local Only) | Ad-hoc source/target literal or regex pattern check. |

### 3.3 Reviewer Workspace UX (`frontend/`)
- **RWS 2025 Brand Kit:** Galaxy Purple (`#3B006F`), Hillier Pink (`#E50050`), Hidcote Blue (`#7C5BFF` accent only), official RWS logomark, and clean full-screen review layout (setup sidebar auto-minimizes upon file load).
- **Inline Target Editing & Multi-Category Confirmation:** Reviewers can edit any target segment inline (`✏️ Edit`), copy a Suggested Translation straight into the editor (`← To Target`), apply fixes directly to XLIFF (`✓ Apply to XLIFF`), or copy to clipboard (`📋 Copy`). When a segment is flagged in multiple categories, a confirmation modal displays all active errors on that segment together.
- **Inconsistency Group Resolution:** Clicking **✓ Use for Group** on any Target Inconsistency row designates it as **★ Master Translation** and populates all linked segments with a 1-click fix.
- **Sorting, Cross-Section Filtering & Restorable Archive:** Sort by `SEG #` ascending/descending, click `+N other` to inspect all hits for a single segment across categories, and mark items `✓ Fixed` into a restorable **✓ Reviewed** tab.

---

## 4. AI Governance, Security & Data-Minimization Design

| Layer | Control | Implementation |
| :--- | :--- | :--- |
| **1. Policy Gate** | **PCT vs. DCT Separation** | DCT jobs disable Pass 2 in the UI **and** return `HTTP 403 Forbidden` from `POST /api/pass2/{run_id}`. |
| **2. Data Minimization** | **2-Stage Local-First + ±75c Windows** | Clean segments, non-token categories, and RTE/EU-localized equivalents stay 100% local. Long patent claims are trimmed to ±75 characters around the flagged token (`backend/sanitizer.py`). |
| **3. Provenance & Client Scrubbing** | **Zero Client/Filing Metadata** | `fileName`, file paths, original `seg_id` (replaced by ephemeral `1..N`), and document headers are stripped. Patent/application numbers (`[PAT_REF]`), company names (`[ORG]`), matter codes (`[MATTER_REF]`), emails (`[EMAIL]`), and URLs (`[URL]`) are actively redacted. |
| **4. Credential Security** | **Zero Secrets in Code** | Enterprise credentials are supplied solely via environment variables (`QA_AI_ENABLED`, `QA_AI_ENDPOINT`, `QA_AI_API_KEY`, `QA_AI_MODEL`) or future Entra ID managed identity. |
| **5. Hallucination Guard** | **Local Patch Verification** | Pass 2 outputs only a minimal `["old","new"]` patch on genuine errors (`"j":"err"`). The backend verifies `"old"` literally exists in the target segment before stitching locally. |

---

## 5. Token Economics & Enterprise Capacity Model

Anchored to China's empirical **Gemini 3.8 Flash** benchmark (**\$240/month per 10M words** on legacy 1-call-per-row VBA) and the **September–November 2026 Trados Enterprise steady-state run-rates** (excluding May–August migration ramp-up):

- **Wire Optimization (`backend/pass2_service.py`):** Deduplicating identical hits (~20%), batching 25 unique items per call with one shared compact system prompt, trimming to ±75c windows, and using minified keys (`{"i","c","t","s","g"}`) + minimal `["old","new"]` patches cuts estimated token consumption by **~75–80%**.

| Scenario | Monthly Words | Legacy VBA Est. *(at \$24/1M words)* | New Web App Optimized Tokens / Mo | New Web App Est. Cost *(Gemini 3.8 Flash)* |
| :--- | :---: | :---: | :---: | :---: |
| **China Baseline** *(separate from TE charts)* | 10M | \$240 / mo | ~30M – 35M | **~\$48 – \$60 / mo** |
| **Non-China TE Charts Combined** *(Sep–Nov run-rate)* | ~26M – 28M | ~\$625 – \$670 / mo | ~78M – 98M | **~\$125 – \$170 / mo** |
| **Global Combined Run-Rate** *(TE + China, 100% PCT)* | ~36M – 38M | ~\$865 – \$910 / mo | ~105M – 133M | **~\$175 – \$230 / mo** |
| **Global Growth Headroom** *(+35% TE onboarding, 100% PCT)* | ~50M | ~\$1,200 / mo | ~150M – 175M | **~\$240 – \$300 / mo** |

*Note: Because **DCT** jobs are hard-blocked (0 tokens), actual monthly spend scales strictly with the **PCT percentage** of volume.*

---

## 6. Target Enterprise Deployment & Next Steps

### Phase 1 — Governance Sign-Off & Local Pass 1 Pilot *(Current)*
- Complete EnTech / AI Governance review of this Solution Design and repository.
- Pilot Pass 1 Local-Only across Protect – LS (including Japan interim use) with zero external AI calls.

### Phase 2 — Enterprise Hosting & Gemini Enterprise Plus Integration
- Deploy FastAPI container to RWS internal cloud (e.g., **Azure App Service / Container Apps**) behind **Microsoft Entra ID (SSO)**.
- Connect `backend/pass2_service.py` to **RWS Gemini Enterprise Plus** via managed identity / enterprise gateway endpoint (removing the dev test-key input from production builds).
- Add structured audit logging (job type, user identity, batch counts, token usage — **never** logging client segment text).

### Phase 3 — Trados Enterprise Integration
- Optional Trados Enterprise API integration to pull `.sdlxliff` files directly by Project/Job ID and **auto-enforce PCT vs. DCT** from project metadata rather than manual selection.

---

## 7. Repository Structure & Configuration

```text
qa-toolkit-web/
├── backend/
│   ├── main.py              # FastAPI endpoints (/api/analyze, /api/pass2, /api/export, /api/export-xliff)
│   ├── models.py            # Pydantic schemas (JobType, QAIssue, GovernanceSummary, Pass2RunResult)
│   ├── xliff_parser.py      # Trados Enterprise .sdlxliff / XLIFF 1.2 & 2.0 in-memory parser
│   ├── xliff_updater.py     # Tag-preserving in-memory XLIFF updater
│   ├── qa_engine.py         # Pass 1 deterministic Unicode QA engine (11 categories)
│   ├── locale_rules.py      # European decimals, sub/superscripts, ordinals, ranges, symbols, EU acronyms
│   ├── rte_knowledge.py     # Loader for 22-language reviewed RTE abbreviation equivalents
│   ├── sanitizer.py         # Client/patent reference scrubber & ±75-char context window extractor
│   ├── pass2_service.py     # Deduplicated, 25-item batched Pass 2 service + local patch stitcher
│   ├── exporter.py          # RWS-branded multi-tab Excel (.xlsx) report generator
│   ├── sample_data.py       # Built-in synthetic EN->DE patent demo file
│   └── data/
│       └── rte_equivalents.json  # Derived read-only snapshot (111 terms across 22 languages)
├── frontend/
│   ├── index.html           # RWS-branded SPA shell & multi-issue modal
│   ├── styles.css           # Official RWS 2025 Brand Kit styling
│   ├── app.js               # Interactive review table, inline editor, inconsistency grouping, XLIFF staging
│   └── assets/              # Official RWS logomark assets
├── docs/
│   └── SOLUTION_DESIGN.md   # This Solution Design Document
├── requirements.txt
└── README.md
```

### Environment Variables (Production Enterprise Pass 2)
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `QA_AI_ENABLED` | `false` | Master switch for live enterprise Pass 2 (`true` / `false`). |
| `QA_AI_ENDPOINT` | *(empty)* | Approved RWS Gemini Enterprise Plus / enterprise gateway URL. |
| `QA_AI_API_KEY` | *(empty)* | Service credential / bearer token (injected via Key Vault / secret manager). |
| `QA_AI_MODEL` | `gemini-2.5-flash` | Approved Gemini model identifier. |
