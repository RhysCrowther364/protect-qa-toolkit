(() => {
  let uploadedFiles = [];
  let currentResult = null;
  let activeTab = "all"; // "all" | category key | "reviewed" | "governance"
  let categoriesMeta = [];
  let dismissedIds = new Set();        // Reviewed/fixed issue IDs (restorable!)
  let groupMasterChoice = {};          // group_id -> { issueId, targetText }
  let stagedEdits = {};                // `${file_name}::${seg_id}` -> { file_name, seg_id, old_target, new_target }
  let editingIssueId = null;           // Currently open inline Target editor row
  let editingDraftText = null;         // Optional prefilled draft (e.g. copied from Suggested Translation)
  let activeSegFilter = null;          // Optional exact SEG filter when clicking "+N other"
  let hideFalsePositives = false;      // Toggle to hide AI-confirmed false_positive hits
  let pass2Completed = false;          // True once Pass 2 AI has finished on currentResult
  let serverAiConfigured = false;      // True when key is saved in Windows Credential Manager or local .env
  let serverAiKeySource = "none";      // "keyring" | "env" | "none"
  let currentUserEmail = localStorage.getItem("rws_qa_user_email") || "";

  const el = (id) => document.getElementById(id);

  const mainContainer = el("mainContainer");
  const toggleSidebarBtn = el("toggleSidebarBtn");
  const userPillBtn = el("userPillBtn");
  const loginModal = el("loginModal");
  const loginForm = el("loginForm");
  const loginEmailInput = el("loginEmailInput");
  const loginErrorMsg = el("loginErrorMsg");
  const jobRefInput = el("jobRefInput");
  const sortSelect = el("sortSelect");
  const segFilterBar = el("segFilterBar");
  const exportXliffBtn = el("exportXliffBtn");
  const hideFpBtn = el("hideFpBtn");
  const pctAiConfigBox = el("pctAiConfigBox");
  const apiKeyEntryRow = el("apiKeyEntryRow");
  const apiKeySavedRow = el("apiKeySavedRow");
  const apiKeySavedText = el("apiKeySavedText");
  const startApiKeyInput = el("startApiKeyInput");
  const saveApiKeyBtn = el("saveApiKeyBtn");
  const removeApiKeyBtn = el("removeApiKeyBtn");
  const startModelSelect = el("startModelSelect");
  const startBatchLimit = el("startBatchLimit");
  const autoRunPass2 = el("autoRunPass2");
  const fetchModelsBtn = el("fetchModelsBtn");
  const modelFetchStatus = el("modelFetchStatus");
  const multiIssueModal = el("multiIssueModal");
  const modalTitle = el("modalTitle");
  const modalBody = el("modalBody");
  const modalCloseBtn = el("modalCloseBtn");

  modalCloseBtn.addEventListener("click", () => multiIssueModal.classList.add("hidden"));
  multiIssueModal.addEventListener("click", (e) => {
    if (e.target === multiIssueModal) multiIssueModal.classList.add("hidden");
  });

  const dropZone = el("dropZone");
  const xliffInput = el("xliffInput");
  const browseXliffBtn = el("browseXliffBtn");
  const fileList = el("fileList");
  const detectedLangBox = el("detectedLangBox");
  const fallbackLangBox = el("fallbackLangBox");
  const fallbackSrcLang = el("fallbackSrcLang");
  const fallbackTgtLang = el("fallbackTgtLang");
  const fileLangCache = new WeakMap(); // File -> { src, tgt }
  const termInput = el("termInput");
  const loadDemoBtn = el("loadDemoBtn");
  const runQaBtn = el("runQaBtn");
  const categoryList = el("categoryList");
  const optPct = el("optPct");
  const optDct = el("optDct");
  const headerAiBadge = el("headerAiBadge");

  const emptyState = el("emptyState");
  const resultsView = el("resultsView");
  const govBanner = el("govBanner");
  const resultTabs = el("resultTabs");
  const issuesTableWrap = el("issuesTableWrap");
  const issuesTbody = el("issuesTbody");
  const govPreviewWrap = el("govPreviewWrap");
  const searchInput = el("searchInput");
  const exportBtn = el("exportBtn");

  // ------------------------------------------------------------------
  // 1. Load Category Metadata from Backend
  // ------------------------------------------------------------------
  function updateUserUI(isSso = false) {
    if (currentUserEmail) {
      userPillBtn.textContent = isSso ? `👤 ${currentUserEmail}` : `👤 ${currentUserEmail} ▾`;
      loginModal.classList.add("hidden");
    } else {
      userPillBtn.textContent = "👤 Sign in (@rws.com)";
      loginModal.classList.remove("hidden");
      setTimeout(() => loginEmailInput && loginEmailInput.focus(), 50);
    }
  }

  userPillBtn.addEventListener("click", () => {
    loginEmailInput.value = currentUserEmail;
    loginErrorMsg.classList.add("hidden");
    loginModal.classList.remove("hidden");
    loginEmailInput.focus();
  });

  loginForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = (loginEmailInput.value || "").trim().toLowerCase();
    if (!/^[^\s@]+@rws\.com$/i.test(val)) {
      loginErrorMsg.textContent = "Please enter a valid @rws.com email address.";
      loginErrorMsg.classList.remove("hidden");
      return;
    }
    currentUserEmail = val;
    localStorage.setItem("rws_qa_user_email", val);
    loginErrorMsg.classList.add("hidden");
    updateUserUI(false);
  });

  async function initCategories() {
    const res = await fetch("/api/categories");
    const data = await res.json();
    categoriesMeta = data.categories;
    serverAiConfigured = Boolean(data.ai_configured);
    serverAiKeySource = data.ai_key_source || "none";

    if (data.sso_user) {
      currentUserEmail = data.sso_user;
      updateUserUI(true);
    } else {
      updateUserUI(false);
    }

    const verFooter = el("appVersionFooter");
    if (verFooter && data.app_version) {
      verFooter.textContent = `RWS Protect — Patent QA Toolkit · v${data.app_version}`;
    }

    updateApiKeyUI();
    if (serverAiConfigured) {
      // Auto-populate available models using saved Credential Manager / .env key
      fetchModelsFromServer(data.default_model);
    }
    updateJobTypeUI();

    const defaultOn = new Set([
      "basic", "all_caps", "abbreviations", "camel_case",
      "numeric", "alphanum", "num_symbol", "symbol", "checklist"
    ]);

    categoryList.innerHTML = categoriesMeta
      .map((c) => {
        const checked = defaultOn.has(c.key) ? "checked" : "";
        const badge = c.pass2_capable
          ? `<span class="badge badge-teal">Pass 2 Eligible</span>`
          : `<span class="badge badge-slate">Local Only</span>`;
        return `
          <label class="cat-item">
            <input type="checkbox" class="cat-check" value="${c.key}" ${checked} />
            <div class="cat-meta">
              <div class="cat-top">
                <strong>${escapeHtml(c.label)}</strong>
                ${badge}
              </div>
              <div class="cat-desc">${escapeHtml(c.description)}</div>
            </div>
          </label>`;
      })
      .join("");
  }

  function getSelectedCategories() {
    return Array.from(document.querySelectorAll(".cat-check:checked")).map((cb) => cb.value);
  }

  function getJobType() {
    return document.querySelector('input[name="jobType"]:checked').value;
  }

  // ------------------------------------------------------------------
  // 2. Job Type Governance Toggle (PCT vs DCT)
  // ------------------------------------------------------------------
  function updateApiKeyUI() {
    if (serverAiConfigured) {
      apiKeyEntryRow.classList.add("hidden");
      apiKeySavedRow.classList.remove("hidden");
      if (serverAiKeySource === "env") {
        apiKeySavedText.textContent = "✓ Key loaded from local .env";
        removeApiKeyBtn.classList.add("hidden");
      } else {
        apiKeySavedText.textContent = "✓ Key saved (Credential Manager)";
        removeApiKeyBtn.classList.remove("hidden");
      }
    } else {
      apiKeyEntryRow.classList.remove("hidden");
      apiKeySavedRow.classList.add("hidden");
      startApiKeyInput.value = "";
    }
  }

  function updateJobTypeUI() {
    const jt = getJobType();
    optPct.classList.toggle("active", jt === "PCT");
    optDct.classList.toggle("active-dct", jt === "DCT");
    pctAiConfigBox.classList.toggle("hidden", jt !== "PCT");
    if (jt === "DCT") {
      headerAiBadge.textContent = "Pass 2 AI: BLOCKED (DCT Strict Local-Only)";
      headerAiBadge.className = "pill pill-blocked";
      runQaBtn.textContent = "Run Pass 1 Quality Assessment (Local Only)";
    } else if (serverAiConfigured && autoRunPass2.checked) {
      headerAiBadge.textContent = "Pass 2 AI: Key Saved (2-Pass PCT / EP)";
      headerAiBadge.className = "pill pill-local";
      runQaBtn.textContent = "Run 2-Pass QA (Local + Gemini AI)";
    } else {
      headerAiBadge.textContent = "Pass 2 AI: Disabled (PCT / EP Governance Preview)";
      headerAiBadge.className = "pill pill-gov";
      runQaBtn.textContent = "Run Pass 1 Quality Assessment";
    }
  }

  document.querySelectorAll('input[name="jobType"]').forEach((r) => {
    r.addEventListener("change", updateJobTypeUI);
  });
  autoRunPass2.addEventListener("change", updateJobTypeUI);

  function populateModelDropdown(models, preferredModel) {
    if (!models || models.length === 0) return;
    startModelSelect.innerHTML = models
      .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.display_name)} (${escapeHtml(m.id)})</option>`)
      .join("");
    const exactPref = preferredModel && models.find((m) => m.id === preferredModel);
    const hydrogenPref = models.find((m) => /hydrogen/i.test(m.id));
    const flashPref = models.find((m) => /flash/i.test(m.id) && !/lite/i.test(m.id)) || models[0];
    if (exactPref) startModelSelect.value = exactPref.id;
    else if (hydrogenPref) startModelSelect.value = hydrogenPref.id;
    else if (flashPref) startModelSelect.value = flashPref.id;
  }

  async function fetchModelsFromServer(preferredModel) {
    fetchModelsBtn.disabled = true;
    fetchModelsBtn.textContent = "…";
    modelFetchStatus.textContent = "Checking available Gemini models…";
    modelFetchStatus.classList.remove("hidden");
    try {
      const res = await fetch("/api/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not list models");
      const models = data.models || [];
      if (models.length === 0) throw new Error("No generateContent Gemini models returned for this key.");

      populateModelDropdown(models, preferredModel);
      modelFetchStatus.textContent = `✓ Loaded ${models.length} Gemini model(s).`;
    } catch (err) {
      modelFetchStatus.textContent = `⚠ ${err.message}`;
    } finally {
      fetchModelsBtn.disabled = false;
      fetchModelsBtn.textContent = "🔄 Models";
    }
  }

  saveApiKeyBtn.addEventListener("click", async () => {
    const key = (startApiKeyInput.value || "").trim();
    if (!key) {
      modelFetchStatus.textContent = "Paste your pilot Gemini API key first.";
      modelFetchStatus.classList.remove("hidden");
      return;
    }
    saveApiKeyBtn.disabled = true;
    saveApiKeyBtn.textContent = "Checking…";
    modelFetchStatus.textContent = "Validating key with Gemini and saving to Windows Credential Manager…";
    modelFetchStatus.classList.remove("hidden");
    try {
      const res = await fetch("/api/settings/api-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not save API key");
      serverAiConfigured = Boolean(data.configured);
      serverAiKeySource = data.source || "keyring";
      startApiKeyInput.value = "";
      populateModelDropdown(data.models || [], null);
      updateApiKeyUI();
      updateJobTypeUI();
      modelFetchStatus.textContent = `✓ Key saved in Windows Credential Manager (${(data.models || []).length} models available).`;
    } catch (err) {
      modelFetchStatus.textContent = `⚠ ${err.message}`;
    } finally {
      saveApiKeyBtn.disabled = false;
      saveApiKeyBtn.textContent = "Save Key";
    }
  });

  removeApiKeyBtn.addEventListener("click", async () => {
    removeApiKeyBtn.disabled = true;
    try {
      const res = await fetch("/api/settings/api-key", { method: "DELETE" });
      const data = await res.json();
      serverAiConfigured = Boolean(data.configured);
      serverAiKeySource = data.source || "none";
      updateApiKeyUI();
      updateJobTypeUI();
      modelFetchStatus.textContent = "Key removed from Windows Credential Manager.";
      modelFetchStatus.classList.remove("hidden");
    } catch (err) {
      modelFetchStatus.textContent = `⚠ ${err.message}`;
    } finally {
      removeApiKeyBtn.disabled = false;
    }
  });

  fetchModelsBtn.addEventListener("click", async () => {
    if (!serverAiConfigured) {
      modelFetchStatus.textContent = "Save your pilot Gemini API key first to load models.";
      modelFetchStatus.classList.remove("hidden");
      return;
    }
    await fetchModelsFromServer(startModelSelect.value || null);
  });

  hideFpBtn.addEventListener("click", () => {
    hideFalsePositives = !hideFalsePositives;
    updateHideFpBtn();
    refreshViews();
  });

  function updateHideFpBtn() {
    if (!currentResult) {
      hideFpBtn.classList.add("hidden");
      return;
    }
    const fpCount = currentResult.issues.filter(
      (i) => !dismissedIds.has(i.id) && i.ai_judgement === "false_positive"
    ).length;
    if (fpCount > 0) {
      hideFpBtn.classList.remove("hidden");
      hideFpBtn.classList.toggle("active", hideFalsePositives);
      hideFpBtn.textContent = hideFalsePositives
        ? `Showing Real Issues (${fpCount} AI FPs hidden)`
        : `Hide AI False Positives (${fpCount})`;
    } else {
      hideFpBtn.classList.add("hidden");
    }
  }

  el("selectAllCats").addEventListener("click", () => {
    document.querySelectorAll(".cat-check").forEach((cb) => (cb.checked = true));
  });
  el("clearAllCats").addEventListener("click", () => {
    document.querySelectorAll(".cat-check").forEach((cb) => (cb.checked = false));
  });

  // ------------------------------------------------------------------
  // 3. File Upload & Drag-and-Drop
  // ------------------------------------------------------------------
  browseXliffBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    xliffInput.click();
  });
  dropZone.addEventListener("click", () => xliffInput.click());

  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    addFiles(Array.from(e.dataTransfer.files));
  });
  xliffInput.addEventListener("change", () => {
    addFiles(Array.from(xliffInput.files));
    xliffInput.value = "";
  });

  function formatLangPlainText(code) {
    if (!code) return "Unknown";
    try {
      const dn = new Intl.DisplayNames(["en"], { type: "language" });
      const label = dn.of(code);
      if (label && label.toLowerCase() !== code.toLowerCase()) {
        return `${label} (${code})`;
      }
    } catch (_) {}
    return code;
  }

  function isCjkCode(code) {
    if (!code) return false;
    const base = code.trim().toLowerCase().replace("_", "-").split("-")[0];
    return base === "zh" || base === "ja" || base === "ko";
  }

  function resolveProfileLabel(src, tgt) {
    const sCjk = isCjkCode(src);
    const tCjk = isCjkCode(tgt);
    if (sCjk && tCjk) return "Asian (CJK) ↔ Asian (CJK)";
    if (!sCjk && tCjk) return "European → Asian (CJK)";
    if (sCjk && !tCjk) return "Asian (CJK) → European";
    return "European ↔ European";
  }

  async function detectXliffLanguages(file) {
    if (fileLangCache.has(file)) return fileLangCache.get(file);
    try {
      // Read only the first 64 KB to locate <file source-language="..." target-language="..."> instantly
      const head = await file.slice(0, 65536).text();
      const sMatch = head.match(/\b(?:source-language|srcLang)\s*=\s*["']([^"']+)["']/i);
      const tMatch = head.match(/\b(?:target-language|trgLang)\s*=\s*["']([^"']+)["']/i);
      const info = {
        src: sMatch ? sMatch[1].trim() : "",
        tgt: tMatch ? tMatch[1].trim() : "",
      };
      fileLangCache.set(file, info);
      return info;
    } catch (_) {
      const info = { src: "", tgt: "" };
      fileLangCache.set(file, info);
      return info;
    }
  }

  async function updateDetectedLangDisplay() {
    if (uploadedFiles.length === 0) {
      detectedLangBox.classList.add("hidden");
      detectedLangBox.innerHTML = "";
      fallbackLangBox.classList.add("hidden");
      return;
    }
    const pairs = [];
    let anyMissing = false;
    for (const f of uploadedFiles) {
      const info = await detectXliffLanguages(f);
      if (!info.src || !info.tgt) {
        anyMissing = true;
      } else {
        const key = `${info.src}→${info.tgt}`;
        if (!pairs.some((p) => p.key === key)) {
          pairs.push({ key, src: info.src, tgt: info.tgt });
        }
      }
    }

    if (pairs.length > 0) {
      const lines = pairs.map((p) => {
        const profile = resolveProfileLabel(p.src, p.tgt);
        return `<div><strong>Detected Language Pair:</strong> ${escapeHtml(formatLangPlainText(p.src))} → ${escapeHtml(formatLangPlainText(p.tgt))}</div>` +
               `<div class="tiny muted">Active Rule Profile: <strong>${escapeHtml(profile)}</strong></div>`;
      });
      detectedLangBox.innerHTML = lines.join("");
      detectedLangBox.classList.remove("hidden");
    } else {
      detectedLangBox.classList.add("hidden");
      detectedLangBox.innerHTML = "";
    }

    if (anyMissing) {
      fallbackLangBox.classList.remove("hidden");
    } else {
      fallbackLangBox.classList.add("hidden");
      fallbackSrcLang.value = "";
      fallbackTgtLang.value = "";
    }
  }

  function addFiles(files) {
    for (const f of files) {
      if (!uploadedFiles.some((x) => x.name === f.name && x.size === f.size)) {
        uploadedFiles.push(f);
      }
    }
    renderFileList();
  }

  function renderFileList() {
    fileList.innerHTML = uploadedFiles
      .map(
        (f, i) => `
        <li class="file-item">
          <span>${escapeHtml(f.name)} <span class="muted">(${(f.size / 1024).toFixed(1)} KB)</span></span>
          <button type="button" data-idx="${i}" title="Remove">✕</button>
        </li>`
      )
      .join("");
    fileList.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        uploadedFiles.splice(Number(btn.dataset.idx), 1);
        renderFileList();
      });
    });
    runQaBtn.disabled = uploadedFiles.length === 0;
    updateDetectedLangDisplay();
  }

  function validateCustomRegexInputs() {
    const errBox = el("customRegexError");
    if (!errBox) return true;
    const isRegex = el("customRegex").checked;
    if (!isRegex) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
      return true;
    }
    const checks = [
      ["Source", (el("customSrc").value || "").trim()],
      ["Target", (el("customTgt").value || "").trim()],
    ];
    for (const [label, pat] of checks) {
      if (!pat) continue;
      // Allow Python \p{...} Unicode property classes (validated by backend `regex` engine)
      const jsSafePat = pat.replace(/\\p\{[^}]+\}/g, "a").replace(/\\P\{[^}]+\}/g, "a");
      try {
        new RegExp(jsSafePat, "i");
      } catch (e) {
        errBox.textContent = `⚠ Invalid Custom ${label} regex: ${e.message}`;
        errBox.classList.remove("hidden");
        return false;
      }
    }
    errBox.classList.add("hidden");
    errBox.textContent = "";
    return true;
  }

  ["customSrc", "customTgt", "customRegex"].forEach((id) => {
    const node = el(id);
    if (node) node.addEventListener(id === "customRegex" ? "change" : "input", validateCustomRegexInputs);
  });

  // ------------------------------------------------------------------
  // 4. Execute QA Analysis (Uploaded Files or Built-in Demo)
  // ------------------------------------------------------------------
  runQaBtn.addEventListener("click", async () => {
    if (uploadedFiles.length === 0) return;
    if (!validateCustomRegexInputs()) return;
    runQaBtn.disabled = true;
    runQaBtn.textContent = "Running Local Pass 1 Checks…";

    try {
      const fd = new FormData();
      uploadedFiles.forEach((f) => fd.append("files", f));
      if (termInput.files.length > 0) {
        fd.append("termlist", termInput.files[0]);
      }
      fd.append("job_type", getJobType());
      fd.append("user_email", currentUserEmail || "");
      fd.append("job_ref", (jobRefInput.value || "").trim());
      fd.append("categories", JSON.stringify(getSelectedCategories()));
      fd.append("skip_locked", String(el("skipLocked").checked));
      fd.append("min_caps_len", el("minCapsLen").value || "2");
      fd.append("custom_src", el("customSrc").value || "");
      fd.append("custom_tgt", el("customTgt").value || "");
      fd.append("custom_regex", String(el("customRegex").checked));
      if (fallbackSrcLang && fallbackSrcLang.value) {
        fd.append("fallback_source_lang", fallbackSrcLang.value);
      }
      if (fallbackTgtLang && fallbackTgtLang.value) {
        fd.append("fallback_target_lang", fallbackTgtLang.value);
      }

      const res = await fetch("/api/analyze", { method: "POST", body: fd });
      if (!res.ok) {
        const err = await res.json();
        const detail = err.detail || "Analysis failed";
        if (/Invalid Custom .* regex|Custom regex timed out/i.test(detail)) {
          const errBox = el("customRegexError");
          if (errBox) {
            errBox.textContent = `⚠ ${detail}`;
            errBox.classList.remove("hidden");
          }
        }
        throw new Error(detail);
      }
      const data = await res.json();
      renderResults(data);
      await maybeAutoRunPass2(data);
    } catch (err) {
      alert("Error: " + err.message);
    } finally {
      runQaBtn.disabled = uploadedFiles.length === 0;
      updateJobTypeUI();
    }
  });

  loadDemoBtn.addEventListener("click", async () => {
    loadDemoBtn.disabled = true;
    loadDemoBtn.textContent = "Running Patent Demo…";
    try {
      const fd = new FormData();
      fd.append("job_type", getJobType());
      fd.append("user_email", currentUserEmail || "");
      fd.append("job_ref", (jobRefInput.value || "").trim());
      fd.append("categories", JSON.stringify(getSelectedCategories()));
      fd.append("skip_locked", String(el("skipLocked").checked));
      fd.append("min_caps_len", el("minCapsLen").value || "2");

      const res = await fetch("/api/demo", { method: "POST", body: fd });
      if (!res.ok) throw new Error("Demo request failed");
      const data = await res.json();
      renderResults(data);
      await maybeAutoRunPass2(data);
    } catch (err) {
      alert("Error: " + err.message);
    } finally {
      loadDemoBtn.disabled = false;
      loadDemoBtn.textContent = "⚡ Run Built-in Patent Demo (EN → DE)";
    }
  });

  async function maybeAutoRunPass2(data) {
    if (!data || !data.governance || !data.governance.ai_allowed_by_policy) return;
    if (data.governance.ai_eligible_issues === 0) return;
    if (!serverAiConfigured || !autoRunPass2.checked) return;

    const batchCount = data.governance.token_budget ? data.governance.token_budget.batch_count : 1;
    const maxB = Number(startBatchLimit.value) > 0 ? Number(startBatchLimit.value) : null;
    const totalB = maxB ? Math.min(maxB, batchCount) : batchCount;
    const model = startModelSelect.value || "gemini-4-hydrogen";

    const renderProgressBanner = (doneB, totB, pct, verdicts, errs, fps, tokTot = 0) => {
      const tokTxt = tokTot > 0 ? ` · ${tokTot.toLocaleString()} actual tokens` : "";
      govBanner.className = "gov-banner pct";
      govBanner.innerHTML = `
        <div class="p2-progress-wrap">
          <div class="p2-progress-top">
            <span>⏳ <strong>Pass 2 AI (${escapeHtml(model)})</strong>: Batch ${doneB} / ${totB} (${pct}%) · ${verdicts} triaged (${errs} true, ${fps} false pos)${tokTxt}</span>
            <span class="badge badge-teal">PCT · ${pct}%</span>
          </div>
          <div class="p2-progress-track">
            <div class="p2-progress-fill" style="width:${Math.max(4, pct)}%;"></div>
          </div>
        </div>
      `;
    };

    renderProgressBanner(0, totalB, 0, 0, 0, 0, 0);

    try {
      const res = await fetch(`/api/pass2-stream/${data.run_id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, max_batches: maxB }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Pass 2 failed");
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() || "";

        for (const line of lines) {
          if (!line.trim()) continue;
          const evt = JSON.parse(line);
          if (evt.type === "start") {
            renderProgressBanner(0, evt.total_batches, 0, 0, 0, 0, 0);
          } else if (evt.type === "progress") {
            renderProgressBanner(
              evt.completed_batches,
              evt.total_batches,
              evt.pct,
              evt.verdicts_applied,
              evt.true_issues,
              evt.false_positives,
              evt.actual_total_tokens || 0
            );
          } else if (evt.type === "done") {
            if (evt.updated_issues && evt.updated_issues.length > 0) {
              currentResult.issues = evt.updated_issues;
            }
            pass2Completed = true;
            const fpCount = currentResult.issues.filter((i) => i.ai_judgement === "false_positive").length;
            const errCount = currentResult.issues.filter((i) => i.ai_judgement === "true_issue").length;
            const tokStr = evt.actual_total_tokens
              ? ` · <strong>${evt.actual_total_tokens.toLocaleString()} actual tokens</strong> (${(evt.actual_input_tokens || 0).toLocaleString()} in / ${(evt.actual_output_tokens || 0).toLocaleString()} out)`
              : "";
            el("kpiAiPolicy").textContent = `${errCount} true / ${fpCount} false pos`;
            govBanner.className = "gov-banner pct";
            govBanner.innerHTML = `
              <span>✓ <strong>2-Pass Complete (${escapeHtml(model)})</strong>: <strong>${errCount} true issue(s)</strong>, <strong>${fpCount} false positive(s)</strong>${tokStr}</span>
              <span class="badge badge-teal">PCT / EP · 100%</span>
            `;
            updateHideFpBtn();
            refreshViews();
          }
        }
      }
    } catch (err) {
      govBanner.className = "gov-banner dct";
      govBanner.innerHTML = `
        <span>⚠ Pass 1 succeeded, but Pass 2 AI failed: ${escapeHtml(err.message)}</span>
        <span class="badge badge-red">Pass 2 Error</span>
      `;
    }
  }

  // ------------------------------------------------------------------
  // 5. Sidebar Collapse Toggle (Auto-minimizes on QA run for full-screen review)
  // ------------------------------------------------------------------
  function setSidebarCollapsed(collapsed) {
    mainContainer.classList.toggle("sidebar-collapsed", collapsed);
    toggleSidebarBtn.textContent = collapsed ? "☰ Show Setup / Files" : "✕ Hide Setup";
  }

  toggleSidebarBtn.addEventListener("click", () => {
    setSidebarCollapsed(!mainContainer.classList.contains("sidebar-collapsed"));
  });

  // ------------------------------------------------------------------
  // 6. Render Results, Tabs & Governance Payload Inspector
  // ------------------------------------------------------------------
  function renderResults(data) {
    currentResult = data;
    activeTab = "all";
    dismissedIds = new Set();
    groupMasterChoice = {};
    stagedEdits = {};
    editingIssueId = null;
    editingDraftText = null;
    activeSegFilter = null;
    hideFalsePositives = false;
    pass2Completed = false;
    updateExportXliffBtn();
    updateHideFpBtn();

    emptyState.classList.add("hidden");
    resultsView.classList.remove("hidden");
    toggleSidebarBtn.classList.remove("hidden");
    setSidebarCollapsed(true); // Full-screen QA workspace automatically!

    const g = data.governance;
    const parseWarnBanner = el("parseWarningBanner");
    if (parseWarnBanner) {
      const warnings = (data.files || []).map((f) => f.parse_warning).filter(Boolean);
      if (warnings.length > 0) {
        parseWarnBanner.classList.remove("hidden");
        parseWarnBanner.innerHTML = `<span>⚠️ <strong>XML Integrity Warning:</strong> ${warnings.map((w) => escapeHtml(w)).join(" · ")}</span>`;
      } else {
        parseWarnBanner.classList.add("hidden");
        parseWarnBanner.innerHTML = "";
      }
    }
    const verFooter = el("appVersionFooter");
    if (verFooter && data.app_version) {
      verFooter.textContent = `RWS Protect — Patent QA Toolkit · v${data.app_version}`;
    }

    govBanner.className = "gov-banner " + (g.job_type === "PCT" ? "pct" : "dct");
    govBanner.innerHTML = `
      <span>${g.job_type === "PCT" ? "🛡️" : "🔒"} ${escapeHtml(g.policy_banner)}</span>
      <span class="badge ${g.job_type === "PCT" ? "badge-teal" : "badge-red"}">${g.job_type === "PCT" ? "PCT / EP" : g.job_type}</span>
    `;

    el("kpiSegments").textContent = g.segments_checked;
    const f0 = data.files[0];
    const prof = g.rule_profile ? ` · ${g.rule_profile}` : "";
    el("kpiLangPair").textContent =
      data.files.length > 1
        ? `${data.files.length} files (${f0.source_lang} → ${f0.target_lang})${prof}`
        : `${f0.source_lang} → ${f0.target_lang}${prof}`;

    el("kpiTime").textContent = `Completed in ${data.elapsed_ms} ms (100% local)`;
    el("kpiLocalPct").textContent = `${g.data_minimization_pct}%`;
    el("kpiLocalCount").textContent = `${g.segments_kept_local_only} of ${g.segments_checked} segments never leave local`;
    el("kpiAiHits").textContent = g.ai_eligible_issues;
    el("kpiAiPolicy").textContent = g.ai_allowed_by_policy
      ? "PCT / EP — Preview Only (AI Off)"
      : "DCT — Hard-Blocked by Policy";

    refreshViews();
  }

  function refreshViews() {
    if (!currentResult) return;
    const activeCount = currentResult.issues.filter(
      (i) => !dismissedIds.has(i.id) && !(hideFalsePositives && i.ai_judgement === "false_positive")
    ).length;
    el("kpiIssues").textContent = activeCount;
    updateHideFpBtn();
    renderTabs();
    renderActiveTabContent();
  }

  function renderTabs() {
    const g = currentResult.governance;
    const activeIssues = currentResult.issues.filter((i) => !dismissedIds.has(i.id));
    const countsByCat = {};
    for (const iss of activeIssues) {
      countsByCat[iss.category] = (countsByCat[iss.category] || 0) + 1;
    }

    const tabs = [
      { key: "all", label: "All Issues", count: activeIssues.length, cls: "" },
      ...currentResult.categories.map((c) => ({
        key: c.key,
        label: c.sheet_name,
        count: countsByCat[c.key] || 0,
        cls: "",
      })),
      {
        key: "reviewed",
        label: "✓ Reviewed",
        count: dismissedIds.size,
        cls: "tab-reviewed",
      },
      {
        key: "governance",
        label: "🛡️ AI Governance & Pass 2 Preview",
        count: g.ai_eligible_issues,
        cls: "tab-gov",
      },
    ];

    resultTabs.innerHTML = tabs
      .map(
        (t) => `
        <button type="button" class="tab-btn ${t.cls} ${activeTab === t.key ? "active" : ""}" data-tab="${t.key}">
          ${escapeHtml(t.label)}
          <span class="tab-count ${t.count === 0 ? "zero" : ""}">${t.count}</span>
        </button>`
      )
      .join("");

    resultTabs.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeTab = btn.dataset.tab;
        renderTabs();
        renderActiveTabContent();
      });
    });
  }

  function segSortKey(segId) {
    const m = String(segId || "").match(/^(\d+)(.*)$/);
    if (m) return [parseInt(m[1], 10), m[2] || ""];
    return [Number.MAX_SAFE_INTEGER, String(segId || "")];
  }

  function compareSeg(a, b, dir = 1) {
    const [na, sa] = segSortKey(a.seg_id);
    const [nb, sb] = segSortKey(b.seg_id);
    if (na !== nb) return (na - nb) * dir;
    return sa.localeCompare(sb) * dir;
  }

  function renderActiveTabContent() {
    if (!currentResult) return;

    if (activeTab === "governance") {
      segFilterBar.classList.add("hidden");
      issuesTableWrap.classList.add("hidden");
      govPreviewWrap.classList.remove("hidden");
      renderGovernancePreview();
      return;
    }

    govPreviewWrap.classList.add("hidden");
    issuesTableWrap.classList.remove("hidden");

    const isReviewedTab = activeTab === "reviewed";

    // Render active SEG filter bar if user clicked "+N other"
    if (activeSegFilter) {
      segFilterBar.classList.remove("hidden");
      segFilterBar.innerHTML = `
        <span>Showing all hits for <strong>SEG ${escapeHtml(activeSegFilter)}</strong> across sections.</span>
        <button type="button" id="clearSegFilterBtn" class="link-btn">✕ Clear SEG Filter</button>
      `;
      el("clearSegFilterBtn").addEventListener("click", () => {
        activeSegFilter = null;
        renderActiveTabContent();
      });
    } else if (isReviewedTab && dismissedIds.size > 0) {
      segFilterBar.classList.remove("hidden");
      segFilterBar.innerHTML = `
        <span><strong>${dismissedIds.size} reviewed / fixed issue(s)</strong> stored safely — restore any item if removed by mistake.</span>
        <button type="button" id="restoreAllBtn" class="btn-restore">↩ Restore All</button>
      `;
      el("restoreAllBtn").addEventListener("click", () => {
        dismissedIds.clear();
        refreshViews();
      });
    } else {
      segFilterBar.classList.add("hidden");
    }

    // Count how many active issues exist per (file_name, seg_id) to show "+N other" badge
    const segHitCounts = {};
    for (const iss of currentResult.issues) {
      if (!dismissedIds.has(iss.id)) {
        const k = `${iss.file_name}::${iss.seg_id}`;
        segHitCounts[k] = (segHitCounts[k] || 0) + 1;
      }
    }

    const q = (searchInput.value || "").trim().toLowerCase();
    let filtered = currentResult.issues.filter((iss) => {
      const isDismissed = dismissedIds.has(iss.id);
      if (isReviewedTab ? !isDismissed : isDismissed) return false;
      if (!isReviewedTab && hideFalsePositives && iss.ai_judgement === "false_positive") return false;
      if (activeSegFilter && iss.seg_id !== activeSegFilter) return false;
      if (!isReviewedTab && activeTab !== "all" && !activeSegFilter && iss.category !== activeTab) return false;
      if (!q) return true;
      return (
        iss.seg_id.toLowerCase().includes(q) ||
        iss.source.toLowerCase().includes(q) ||
        iss.target.toLowerCase().includes(q) ||
        iss.rule_hit.toLowerCase().includes(q) ||
        iss.detail.toLowerCase().includes(q) ||
        (iss.group_id || "").toLowerCase().includes(q)
      );
    });

    // Apply Sort (Category/Groups default, or SEG # Asc/Desc)
    const sortMode = sortSelect.value;
    if (sortMode === "seg_asc") {
      filtered = [...filtered].sort((a, b) => compareSeg(a, b, 1));
    } else if (sortMode === "seg_desc") {
      filtered = [...filtered].sort((a, b) => compareSeg(a, b, -1));
    }

    if (filtered.length === 0) {
      const emptyMsg = isReviewedTab
        ? "No reviewed/dismissed issues yet. Click '✓ Fixed' on any issue to move it here."
        : "No active issues found in this view.";
      issuesTbody.innerHTML = `<tr><td colspan="8" style="text-align:center; padding:32px; color:#64748b;">${emptyMsg}</td></tr>`;
      return;
    }

    // Assign alternating visual accent per inconsistency group_id
    const groupColorToggle = {};
    let gToggle = false;

    issuesTbody.innerHTML = filtered
      .map((iss) => {
        let rowCls = "";
        if (iss.group_id) {
          if (!(iss.group_id in groupColorToggle)) {
            gToggle = !gToggle;
            groupColorToggle[iss.group_id] = gToggle;
          }
          rowCls = groupColorToggle[iss.group_id] ? "inc-group-row" : "inc-group-alt";
        }

        const masterChoice = iss.group_id ? groupMasterChoice[iss.group_id] : null;
        const isMasterRow = masterChoice && masterChoice.issueId === iss.id;
        if (isMasterRow) rowCls += " inc-master-row";

        const totalForSeg = segHitCounts[`${iss.file_name}::${iss.seg_id}`] || 1;
        const otherHitsBadge =
          !isReviewedTab && totalForSeg > 1 && !activeSegFilter
            ? `<div><button type="button" class="seg-multi-btn" data-seg="${escapeHtml(iss.seg_id)}" title="Show all ${totalForSeg} hits for SEG ${escapeHtml(iss.seg_id)} across sections">+${totalForSeg - 1} other</button></div>`
            : "";

        const groupBadge = iss.group_id
          ? `<div><span class="group-pill">🔗 ${escapeHtml(iss.group_id)} (${iss.group_size})</span></div>`
          : "";

        // "Use for Group" button on Inconsistency in Target rows
        const masterBtn =
          !isReviewedTab && iss.group_id && iss.rule_hit === "Inconsistency in Target"
            ? `<div><button type="button" class="btn-master ${isMasterRow ? "is-master" : ""}" data-group-id="${escapeHtml(iss.group_id)}" data-issue-id="${escapeHtml(iss.id)}">${isMasterRow ? "★ Master Translation" : "✓ Use for Group"}</button></div>`
            : "";

        const pass2Badge = iss.ai_judgement
          ? `<div><span class="badge ${iss.ai_judgement === "false_positive" ? "badge-slate" : iss.ai_judgement === "true_issue" ? "badge-red" : "badge-amber"}">${escapeHtml(iss.ai_judgement)}</span>${iss.ai_confidence != null ? ` <span class="tiny muted">${iss.ai_confidence}%</span>` : ""}</div>${iss.ai_reason ? `<div class="tiny muted" style="margin-top:3px;">${escapeHtml(iss.ai_reason)}</div>` : ""}`
          : iss.ai_eligible
          ? `<span class="badge badge-teal">${pass2Completed ? "Needs Review" : "PCT / EP Eligible"}</span>`
          : `<span class="badge badge-slate">Local Only</span>`;

        // Effective Suggested Translation: group master choice OR local/AI suggestion
        let effectiveSuggestion = iss.suggested_target;
        let effectiveSource = iss.suggestion_source;
        if (masterChoice && !isMasterRow) {
          effectiveSuggestion = masterChoice.targetText;
          effectiveSource = "group_master";
        }

        const editKey = `${iss.file_name}::${iss.seg_id}`;
        const stagedObj = stagedEdits[editKey];
        const currentTargetText = stagedObj ? stagedObj.new_target : iss.target;
        const isStagedHere = Boolean(stagedObj);
        if (isStagedHere) rowCls += " staged-row";

        const isEditingThis = editingIssueId === iss.id;
        let targetCellHtml = "";
        if (isEditingThis) {
          const draftVal = editingDraftText !== null ? editingDraftText : currentTargetText;
          targetCellHtml = `
            <div class="inline-editor">
              <textarea id="inlineTgtArea">${escapeHtml(draftVal)}</textarea>
              <div class="inline-editor-actions">
                <button type="button" class="apply-xliff-btn staged" id="saveInlineEditBtn" data-issue-id="${escapeHtml(iss.id)}">✓ Save &amp; Apply to XLIFF</button>
                <button type="button" class="btn-dismiss" id="cancelInlineEditBtn">Cancel</button>
              </div>
            </div>`;
        } else {
          const stagedBadge = isStagedHere ? `<span class="staged-pill">✓ Edited for XLIFF</span>` : "";
          const editBtn = !isReviewedTab
            ? `<button type="button" class="edit-tgt-btn" data-edit-id="${escapeHtml(iss.id)}" title="Edit target segment directly and apply to XLIFF">✏️ Edit</button>`
            : "";
          targetCellHtml = `
            <div>${highlightTokens(currentTargetText, iss.rule_hit)}${stagedBadge}</div>
            <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
              ${editBtn}
              ${masterBtn}
            </div>`;
        }

        let suggCell = `<span class="tiny muted">—</span>`;
        if (isMasterRow) {
          suggCell = `<span class="badge badge-teal">★ Selected as Master</span>`;
        } else if (effectiveSuggestion) {
          const srcTag =
            effectiveSource === "ai"
              ? `<span class="badge badge-teal">AI</span>`
              : effectiveSource === "group_master"
              ? `<span class="badge badge-teal">Group Master</span>`
              : `<span class="badge badge-slate">Local Fix</span>`;
          suggCell = `
            <div class="sugg-box">
              <div class="sugg-text">${escapeHtml(effectiveSuggestion)}</div>
              <div class="sugg-footer">
                ${srcTag}
                <div style="display:flex; gap:4px; flex-wrap:wrap;">
                  ${!isReviewedTab ? `<button type="button" class="edit-tgt-btn copy-to-tgt-btn" style="margin-top:0;" data-issue-id="${escapeHtml(iss.id)}" data-sugg-text="${escapeHtml(effectiveSuggestion)}" title="Copy suggested translation into Target editor so you can tweak it before saving">← To Target</button>` : ""}
                  ${!isReviewedTab ? `<button type="button" class="apply-xliff-btn" data-issue-id="${escapeHtml(iss.id)}" data-new-text="${escapeHtml(effectiveSuggestion)}" title="Apply fix to XLIFF and move to Reviewed">✓ Apply to XLIFF</button>` : ""}
                  <button type="button" class="copy-te-btn" data-copy-text="${escapeHtml(effectiveSuggestion)}" title="Copy suggested translation to clipboard for Trados Enterprise">
                    📋 Copy
                  </button>
                </div>
              </div>
            </div>`;
        } else if (iss.ai_judgement === "false_positive") {
          suggCell = `<span class="tiny muted">No fix needed (false positive)</span>`;
        } else if (iss.ai_judgement === "needs_review") {
          suggCell = `<span class="tiny muted">Needs review</span>`;
        } else if (iss.ai_judgement === "true_issue") {
          suggCell = `<span class="tiny muted">Manual fix needed</span>`;
        } else if (iss.ai_eligible) {
          suggCell = pass2Completed
            ? `<span class="tiny muted">Needs review</span>`
            : `<span class="tiny muted">Awaiting Pass 2 AI</span>`;
        }

        const actionBtn = isReviewedTab
          ? `<button type="button" class="btn-restore" data-restore-id="${escapeHtml(iss.id)}">↩ Restore</button>`
          : `<button type="button" class="btn-dismiss" data-dismiss-id="${escapeHtml(iss.id)}" title="Mark as fixed/reviewed without editing XLIFF">✓ Fixed</button>`;

        return `
          <tr class="${rowCls}">
            <td>
              <span class="sev-dot sev-${iss.severity}"></span><strong>${escapeHtml(iss.seg_id)}</strong>
              ${otherHitsBadge}
            </td>
            <td>
              <strong>${escapeHtml(iss.sheet_name)}</strong>
              ${groupBadge}
              <div class="tiny muted">${escapeHtml(iss.file_name)}</div>
            </td>
            <td>${highlightTokens(iss.source, iss.rule_hit)}</td>
            <td>${targetCellHtml}</td>
            <td>
              <div class="hit-chip">${escapeHtml(iss.rule_hit)}</div>
              <div class="tiny muted">${escapeHtml(iss.detail)}</div>
            </td>
            <td>${suggCell}</td>
            <td>${pass2Badge}</td>
            <td>${actionBtn}</td>
          </tr>`;
      })
      .join("");

    // Wire Inline Target Edit buttons
    issuesTbody.querySelectorAll(".edit-tgt-btn[data-edit-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        editingIssueId = btn.dataset.editId;
        editingDraftText = null;
        renderActiveTabContent();
        const ta = el("inlineTgtArea");
        if (ta) {
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
        }
      });
    });

    // Wire "← To Target" buttons (copies Suggested Translation straight into Target inline editor)
    issuesTbody.querySelectorAll(".copy-to-tgt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        editingIssueId = btn.dataset.issueId;
        editingDraftText = btn.dataset.suggText || "";
        renderActiveTabContent();
        const ta = el("inlineTgtArea");
        if (ta) {
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
        }
      });
    });

    const saveInlineBtn = el("saveInlineEditBtn");
    if (saveInlineBtn) {
      saveInlineBtn.addEventListener("click", () => {
        const iss = currentResult.issues.find((x) => x.id === saveInlineBtn.dataset.issueId);
        const ta = el("inlineTgtArea");
        if (!iss || !ta) return;
        editingIssueId = null;
        editingDraftText = null;
        applyEditWithMultiCheck(iss, ta.value);
      });
    }
    const cancelInlineBtn = el("cancelInlineEditBtn");
    if (cancelInlineBtn) {
      cancelInlineBtn.addEventListener("click", () => {
        editingIssueId = null;
        editingDraftText = null;
        renderActiveTabContent();
      });
    }

    // Wire "✓ Apply to XLIFF" buttons on Suggested Translation cells
    issuesTbody.querySelectorAll(".apply-xliff-btn[data-new-text]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const iss = currentResult.issues.find((x) => x.id === btn.dataset.issueId);
        const newText = btn.dataset.newText || "";
        if (!iss || !newText) return;
        editingIssueId = null;
        applyEditWithMultiCheck(iss, newText);
      });
    });

    // Wire Copy for TE buttons
    issuesTbody.querySelectorAll(".copy-te-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const text = btn.dataset.copyText || "";
        if (!text) return;
        try {
          await navigator.clipboard.writeText(text);
        } catch (_) {
          const ta = document.createElement("textarea");
          ta.value = text;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
        }
        btn.textContent = "✓ Copied for TE";
        btn.classList.add("copied");
        setTimeout(() => {
          btn.textContent = "📋 Copy for TE";
          btn.classList.remove("copied");
        }, 1800);
      });
    });

    // Wire "+N other" cross-section SEG filter buttons
    issuesTbody.querySelectorAll(".seg-multi-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSegFilter = btn.dataset.seg;
        activeTab = "all";
        renderTabs();
        renderActiveTabContent();
      });
    });

    // Wire "Use for Group" master translation buttons
    issuesTbody.querySelectorAll(".btn-master").forEach((btn) => {
      btn.addEventListener("click", () => {
        const gid = btn.dataset.groupId;
        const iid = btn.dataset.issueId;
        const iss = currentResult.issues.find((x) => x.id === iid);
        if (!iss) return;
        if (groupMasterChoice[gid] && groupMasterChoice[gid].issueId === iid) {
          delete groupMasterChoice[gid];
        } else {
          groupMasterChoice[gid] = { issueId: iid, targetText: iss.target };
        }
        renderActiveTabContent();
      });
    });

    // Wire "✓ Fixed" dismiss buttons (also checks for other active issues on the same SEG!)
    issuesTbody.querySelectorAll(".btn-dismiss").forEach((btn) => {
      btn.addEventListener("click", () => {
        const iss = currentResult.issues.find((x) => x.id === btn.dataset.dismissId);
        if (!iss) return;
        const editKey = `${iss.file_name}::${iss.seg_id}`;
        const curText = stagedEdits[editKey] ? stagedEdits[editKey].new_target : iss.target;
        const others = getOtherActiveIssuesForSeg(iss);
        if (others.length > 0) {
          openMultiIssueModal(iss, others, curText, false);
        } else {
          dismissedIds.add(iss.id);
          refreshViews();
        }
      });
    });

    // Wire "↩ Restore" buttons
    issuesTbody.querySelectorAll(".btn-restore").forEach((btn) => {
      btn.addEventListener("click", () => {
        dismissedIds.delete(btn.dataset.restoreId);
        refreshViews();
      });
    });
  }

  // ------------------------------------------------------------------
  // 6b. Multi-Category Segment Check & Direct XLIFF Stage Helper
  // ------------------------------------------------------------------
  function getOtherActiveIssuesForSeg(iss) {
    return currentResult.issues.filter(
      (x) =>
        x.id !== iss.id &&
        x.file_name === iss.file_name &&
        x.seg_id === iss.seg_id &&
        !dismissedIds.has(x.id)
    );
  }

  function applyEditWithMultiCheck(iss, newText) {
    const others = getOtherActiveIssuesForSeg(iss);
    if (others.length === 0) {
      stageSegmentEdit(iss, newText);
      dismissedIds.add(iss.id);
      refreshViews();
      return;
    }
    openMultiIssueModal(iss, others, newText, true);
  }

  function stageSegmentEdit(iss, newText) {
    const editKey = `${iss.file_name}::${iss.seg_id}`;
    if (newText !== iss.target) {
      stagedEdits[editKey] = {
        file_name: iss.file_name,
        seg_id: iss.seg_id,
        old_target: iss.target,
        new_target: newText,
      };
    }
    updateExportXliffBtn();
  }

  function openMultiIssueModal(primaryIss, otherIssues, proposedTarget, isEditAction) {
    const allForSeg = [primaryIss, ...otherIssues];
    modalTitle.textContent = `SEG ${primaryIss.seg_id} — Flagged in ${allForSeg.length} Categories`;

    modalBody.innerHTML = `
      <div class="tiny muted">
        <strong>Source Segment:</strong>
        <div style="background:#f8fafc; border:1px solid #e5e2ec; border-radius:6px; padding:8px; margin-top:4px; color:#141024; font-size:12.5px;">
          ${escapeHtml(primaryIss.source)}
        </div>
      </div>

      <div class="inline-editor">
        <label class="tiny" style="font-weight:700; color:#3b006f;">Target Segment (edit here to fix multiple issues in one go):</label>
        <textarea id="modalTargetText">${escapeHtml(proposedTarget)}</textarea>
      </div>

      <div>
        <div class="tiny" style="font-weight:700; margin-bottom:6px;">Select which issues on SEG ${escapeHtml(primaryIss.seg_id)} are now fixed (unchecked items stay active with your updated target):</div>
        <div class="modal-issue-list">
          ${allForSeg
            .map(
              (item, idx) => `
            <label class="modal-issue-item">
              <input type="checkbox" class="modal-iss-check" value="${escapeHtml(item.id)}" ${idx === 0 ? "checked" : ""} />
              <div>
                <strong>${escapeHtml(item.sheet_name)}</strong>
                <span class="hit-chip" style="margin-left:6px;">${escapeHtml(item.rule_hit)}</span>
                <div class="tiny muted">${escapeHtml(item.detail)}</div>
              </div>
            </label>`
            )
            .join("")}
        </div>
      </div>

      <div class="modal-actions">
        <button type="button" class="btn btn-secondary" id="modalCancelBtn" style="padding:7px 12px; font-size:12.5px;">Cancel</button>
        <button type="button" class="btn btn-export" id="modalApplyCheckedBtn" style="padding:7px 12px; font-size:12.5px;">
          ${isEditAction ? "✓ Save to XLIFF &amp; Mark Checked Fixed" : "✓ Mark Checked Fixed"}
        </button>
        <button type="button" class="btn btn-primary" id="modalApplyAllBtn" style="padding:7px 12px; font-size:12.5px;">
          ${isEditAction ? "✓ Save to XLIFF &amp; Mark ALL Fixed" : "✓ Mark ALL Fixed"}
        </button>
      </div>
    `;

    multiIssueModal.classList.remove("hidden");

    el("modalCancelBtn").addEventListener("click", () => multiIssueModal.classList.add("hidden"));

    el("modalApplyCheckedBtn").addEventListener("click", () => {
      const finalTxt = el("modalTargetText").value;
      stageSegmentEdit(primaryIss, finalTxt);
      modalBody.querySelectorAll(".modal-iss-check:checked").forEach((cb) => dismissedIds.add(cb.value));
      multiIssueModal.classList.add("hidden");
      refreshViews();
    });

    el("modalApplyAllBtn").addEventListener("click", () => {
      const finalTxt = el("modalTargetText").value;
      stageSegmentEdit(primaryIss, finalTxt);
      allForSeg.forEach((item) => dismissedIds.add(item.id));
      multiIssueModal.classList.add("hidden");
      refreshViews();
    });
  }

  function renderGovernancePreview() {
    const g = currentResult.governance;
    if (!g.ai_allowed_by_policy) {
      govPreviewWrap.innerHTML = `
        <div class="gov-box" style="background:#fff1f5; border-color:#fbcfe8;">
          <h3 style="color:#9d0036;">🔒 DCT Job Type — Strict Local-Only Mode Enforced</h3>
          <p>Because this job is classified as <strong>DCT (Direct / National Filing)</strong>, AI Pass 2 is hard-blocked at both the UI and backend API layers (<code>HTTP 403 Forbidden</code>).</p>
          <ul>
            <li><strong>0 segments</strong> are eligible for external AI processing.</li>
            <li><strong>100% of Pass 1 verification</strong> completed locally in memory.</li>
            <li>No API calls, credentials, or outbound network traffic occur.</li>
          </ul>
          <button type="button" id="testPass2Btn" class="btn btn-secondary" style="margin-top:8px;">
            🔒 Verify Backend DCT Block (Test API)
          </button>
          <div id="pass2StatusMsg" style="margin-top:10px;"></div>
        </div>`;
      wirePass2TestBtn();
      return;
    }

    const tb = g.token_budget || {
      raw_eligible_issues: 0,
      unique_items_after_dedup: 0,
      dedup_saved_items: 0,
      batch_count: 0,
      naive_estimated_tokens: 0,
      optimized_estimated_tokens: 0,
      token_savings_pct: 0,
    };

    const batchesHtml =
      !g.sample_batches || g.sample_batches.length === 0
        ? `<p class="muted">No Pass 2 token hits were flagged in this file — 0 segments would need to be sent to AI.</p>`
        : g.sample_batches
            .map(
              (b) => `
          <div class="payload-card">
            <div class="payload-head">
              <span><strong>Batch #${b.batch_number}</strong> · ${b.item_count} unique item(s) · ~${b.estimated_input_tokens} in / ~${b.estimated_output_tokens} out tokens</span>
              <span>Target: ${escapeHtml(g.planned_endpoint)}</span>
            </div>
            <div class="payload-body">
              <div class="stripped-list">
                ${b.redactions_applied.map((s) => `<span class="stripped-tag">✓ Scrubbed/Stripped: ${escapeHtml(s)}</span>`).join("")}
              </div>
              <div class="tiny muted" style="margin-bottom:6px;"><strong>Shared Compact System Prompt (sent once per batch):</strong> ${escapeHtml(b.system_prompt)}</div>
              <pre class="payload-pre">${escapeHtml(JSON.stringify(b.wire_payload, null, 2))}</pre>
            </div>
          </div>`
            )
            .join("");

    govPreviewWrap.innerHTML = `
      <div class="gov-box">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:10px;">
          <h3 style="margin:0;">🛡️ Pass 2 Enterprise AI — Scrubbed &amp; Token-Optimized Pipeline</h3>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <a href="/api/usage-log" class="btn btn-secondary" style="padding:7px 12px; font-size:12.5px; text-decoration:none;" title="Download metadata-only CSV of actual Gemini tokens used across runs (zero client text)">
              📊 Download EnTech Token Log (.csv)
            </a>
            <button type="button" id="testPass2Btn" class="btn btn-primary" style="padding:7px 14px; font-size:12.5px;">
              ${serverAiConfigured ? "▶ Run Live Pass 2 (Saved Key)" : "▶ Run Pass 2 (Dry-Run — Save Key in Setup)"}
            </button>
          </div>
        </div>
        <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; background:#ffffff; border:1px solid #e5e2ec; border-radius:6px; padding:10px; margin-bottom:12px;">
          <span class="tiny" style="font-weight:700; color:#3b006f;">🔑 Key Status: ${serverAiConfigured ? "Saved on this computer (never sent in browser requests)" : "No key saved — open Setup sidebar to save your pilot key"}</span>
          <select id="testModelSelect" class="sort-select" title="Gemini model">
            ${startModelSelect.innerHTML}
          </select>
          <select id="testMaxBatches" class="sort-select" title="Limit batches">
            <option value="0">All Batches</option>
            <option value="1">Test 1 Batch (≤25 items)</option>
            <option value="3">Test 3 Batches (≤75 items)</option>
          </select>
        </div>
        <div id="pass2StatusMsg" style="margin-bottom:10px;"></div>
        <div class="kpi-grid" style="margin-bottom:12px;">
          <div class="kpi-card">
            <span class="kpi-label">Deduped Unique Items</span>
            <strong class="kpi-val">${tb.unique_items_after_dedup}</strong>
            <span class="kpi-sub">${tb.dedup_saved_items} duplicate hit(s) skipped</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Batched API Calls</span>
            <strong class="kpi-val">${tb.batch_count}</strong>
            <span class="kpi-sub">Up to 25 items per single call</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Naive vs. Optimized Tokens</span>
            <strong class="kpi-val">${tb.optimized_estimated_tokens.toLocaleString()}</strong>
            <span class="kpi-sub">Down from ~${tb.naive_estimated_tokens.toLocaleString()} naive tokens</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Company Token Savings</span>
            <strong class="kpi-val text-teal">${tb.token_savings_pct}%</strong>
            <span class="kpi-sub">Via batching + dedup + ±75c windows</span>
          </div>
        </div>
        <ul style="margin:0; padding-left:18px; font-size:12.5px;">
          <li><strong>Zero Provenance Leakage:</strong> File names, paths, original segment IDs, and document headers are completely stripped; items use ephemeral IDs (<code>1..N</code>) mapped back locally.</li>
          <li><strong>Active Client/Patent Scrubbing:</strong> Patent/application numbers (<code>[PAT_REF]</code>), company names (<code>[ORG]</code>), matter codes (<code>[MATTER_REF]</code>), URLs, and emails are redacted before leaving local memory.</li>
          <li><strong>Tight Context Windows:</strong> Long patent claims are trimmed to ±75 characters around the flagged token so whole claims are never transmitted.</li>
          <li><strong>Compact Wire Keys &amp; Local Patching:</strong> <code>i</code>=ephemeral id, <code>c</code>=category, <code>t</code>=flagged token, <code>s</code>=source snippet, <code>g</code>=target snippet. On genuine errors, Pass 2 returns only a minimal <code>["old","new"]</code> patch (~6 tokens), which is stitched locally into the full Trados Enterprise segment for one-click Copy.</li>
        </ul>
      </div>
      <h4 style="margin:0 0 10px;">Inspect Actual Scrubbed Wire Batches (showing up to 3)</h4>
      ${batchesHtml}
    `;
    wirePass2TestBtn();
  }

  function wirePass2TestBtn() {
    const btn = el("testPass2Btn");
    const msg = el("pass2StatusMsg");
    if (!btn || !msg || !currentResult) return;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      const origLabel = btn.textContent;
      btn.textContent = "Running Pass 2…";
      const modelSel = el("testModelSelect");
      const batchSel = el("testMaxBatches");
      const bodyPayload = {
        model: modelSel ? modelSel.value : null,
        max_batches: batchSel && Number(batchSel.value) > 0 ? Number(batchSel.value) : null,
      };
      try {
        const res = await fetch(`/api/pass2/${currentResult.run_id}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(bodyPayload),
        });
        const data = await res.json();
        if (!res.ok) {
          msg.innerHTML = `<div class="gov-banner dct" style="margin:0;">🔒 Backend Enforced Block (HTTP ${res.status}): ${escapeHtml(data.detail)}</div>`;
        } else {
          if (data.updated_issues && data.updated_issues.length > 0) {
            currentResult.issues = data.updated_issues;
            pass2Completed = true;
            const fpCount = data.updated_issues.filter((i) => i.ai_judgement === "false_positive").length;
            const errCount = data.updated_issues.filter((i) => i.ai_judgement === "true_issue").length;
            msg.innerHTML = `<div class="gov-banner pct" style="margin:0;">✓ ${escapeHtml(data.message)} — <strong>${errCount} true issue(s)</strong>, <strong>${fpCount} false positive(s)</strong>. Switch to any category tab to view AI verdicts &amp; patched suggestions!</div>`;
            updateHideFpBtn();
            refreshViews();
          } else {
            msg.innerHTML = `<div class="gov-banner pct" style="margin:0;">✓ ${escapeHtml(data.message)}</div>`;
          }
        }
      } catch (err) {
        msg.innerHTML = `<div class="gov-banner dct" style="margin:0;">Error: ${escapeHtml(err.message)}</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = origLabel;
      }
    });
  }

  searchInput.addEventListener("input", renderActiveTabContent);
  sortSelect.addEventListener("change", renderActiveTabContent);

  function updateExportXliffBtn() {
    const count = Object.keys(stagedEdits).length;
    exportXliffBtn.classList.remove("hidden");
    exportXliffBtn.textContent =
      count > 0 ? `⬇ Download _QA XLIFF (${count} edit${count === 1 ? "" : "s"})` : "⬇ Download _QA XLIFF";
  }

  exportXliffBtn.addEventListener("click", async () => {
    if (!currentResult) return;
    const edits = Object.values(stagedEdits).map((e) => ({
      file_name: e.file_name,
      seg_id: e.seg_id,
      old_target: e.old_target,
      new_target: e.new_target,
    }));

    exportXliffBtn.disabled = true;
    exportXliffBtn.textContent = "Generating _QA XLIFF…";
    try {
      const res = await fetch(`/api/export-xliff/${currentResult.run_id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ edits }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Failed to generate _QA XLIFF");
      }
      const applied = res.headers.get("X-Applied-Count") || String(edits.length);
      const rawSkipped = res.headers.get("X-Skipped-Segments") || "";
      let skipped = rawSkipped;
      try {
        skipped = decodeURIComponent(rawSkipped);
      } catch (_) {}

      const disp = res.headers.get("Content-Disposition") || "";
      const starMatch = disp.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
      const plainMatch = disp.match(/filename="([^"]+)"/i);
      let fname = "Completed_QA.sdlxliff";
      if (starMatch) {
        try {
          fname = decodeURIComponent(starMatch[1].trim());
        } catch (_) {
          fname = plainMatch ? plainMatch[1] : fname;
        }
      } else if (plainMatch) {
        fname = plainMatch[1];
      }

      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);

      if (skipped) {
        const skippedLines = skipped.split(",").map((s) => "• " + s.trim()).join("\n");
        alert(`Completed XLIFF downloaded as ${fname} (${applied} change(s) applied).\n\nThe following segment(s) were skipped to keep the XLIFF 100% safe for Trados Enterprise:\n${skippedLines}`);
      }
    } catch (err) {
      alert("Error: " + err.message);
    } finally {
      exportXliffBtn.disabled = false;
      updateExportXliffBtn();
    }
  });

  exportBtn.addEventListener("click", () => {
    if (!currentResult) return;
    window.location.href = `/api/export/${currentResult.run_id}`;
  });

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function highlightTokens(text, ruleHit) {
    let safe = escapeHtml(text);
    if (!ruleHit) return safe;
    const tokens = ruleHit
      .split("|")
      .map((t) => t.trim())
      .filter((t) => t.length >= 2 && t.length <= 40 && !t.includes("→"));
    for (const tok of tokens) {
      const escapedTok = escapeHtml(tok).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      try {
        safe = safe.replace(new RegExp(escapedTok, "g"), `<mark class="hl">$&</mark>`);
      } catch (_) {}
    }
    return safe;
  }

  initCategories();
  updateJobTypeUI();
})();
