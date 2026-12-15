# RWS Protect — Patent QA Toolkit (Pilot User Guide)

**Version:** `v0.2.2` (Desktop Pilot)  
**Pilot Contact (Keys, Weekly Logs & Support):** Rhys Crowther

---

## 1. Getting Started (First Launch)

1. **Unzip** `ProtectQAToolkit_v0.2.2_win64.zip` to a local folder on your laptop (for example `C:\Users\<your.name>\Desktop\ProtectQAToolkit\`). Do not run it from inside the zip file.
2. Double-click **`ProtectQAToolkit.exe`**. No Python installation or admin rights are required.
3. **If Windows shows a SmartScreen prompt ("Windows protected your PC"):**
   - Click **More info**, then click **Run anyway** (this is expected for an internal pilot build approved by EnTech).
4. The app will open in a dedicated Microsoft Edge window within ~10–20 seconds.
5. **Sign in** with your `@rws.com` email address when prompted (used only to tag your pilot usage log).

---

## 2. Saving Your Pilot API Key (One-Time Setup)

> **Security rule:** Rhys will send your pilot Gemini API key through a **separate channel** from the zip file. Save it inside the app once and **do not paste it into any other tool, email, or document**.

1. In the left **Setup** panel under **Pass 2 AI Review (PCT / EP Only)**, paste your pilot key into the key box and click **Save Key**.
2. The app validates the key and stores it securely in **Windows Credential Manager** (tied to your Windows login—never written to the app folder).
3. Once saved, the box switches to **`✓ Key saved (Credential Manager)`** and you will not need to enter it again. You can click **Remove** at any time to clear it.

---

## 3. Running a QA Check (PCT / EP vs. DCT)

1. **Upload** one or more Trados Enterprise `.sdlxliff` / `.xliff` files (and an optional `.tbx` or `.xlsx` termbase).
2. Enter the **Job Reference** (e.g., matter/order number). **Do not include client names** in the Job Reference field, as this field is recorded in the usage log.
3. Choose the **Job Type**:
   - **PCT / EP:** Pass 1 runs 100% locally; flagged token hits are scrubbed (client/patent references removed) and sent to Pass 2 AI triage.
   - **DCT:** **Strict Local-Only.** Pass 2 AI is hard-blocked by policy—zero text ever leaves your laptop.
4. Click **Run 2-Pass QA** (or **Run Pass 1 Quality Assessment** for DCT).

---

## 4. Reviewing, Editing & Exporting Before You Close

> **Important:** All results and edits are held **in memory only** and are cleared as soon as you close the app window. Always export your files before closing.

- **Editing segments:** Click **✏️ Edit** (or **← To Target** on a suggested fix) and **✓ Apply to XLIFF** to stage changes.
- **Exporting the `_QA` XLIFF:** Click **⬇ Download _QA XLIFF**. This creates a new `<filename>_QA.sdlxliff` file without overwriting your original.
  - Any edit that spans across an inline tag or formatting boundary is **safely skipped** (to protect Trados XML integrity) and listed in the export pop-up with the exact reason—apply those few edits directly in Trados Enterprise.
- **Exporting the Excel Report:** Click **⬇ Export Excel (.xlsx)** for a multi-sheet QA report formatted to BET conventions.
- **If you see a yellow "XML Integrity Warning" banner:** The uploaded file was damaged or truncated. Re-export a fresh `.sdlxliff` from Trados Enterprise and reload it (`_QA` export is automatically blocked on damaged files).

---

## 5. Weekly Usage Log & Reporting Issues

- **Every Friday:** Click **⬇ Export Usage Log (CSV)** in the bottom-right footer of the app and send the file to **Rhys Crowther**.
  - The CSV records only your `@rws.com` email, Job Reference, word/segment counts, and Gemini token totals—**zero client or patent text**.
- **Reporting a problem:** Message **Rhys Crowther** with:
  1. The **version number** shown in the bottom-left footer (e.g., `v0.2.2`),
  2. What you clicked / were doing, and
  3. A screenshot (**cropped to exclude any client or patent text**).
