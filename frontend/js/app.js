/* 简校·离线版 —— 前端交互主控制器（零外部依赖、纯离线运行） */
(function () {
  "use strict";

  const RULE_LABELS = {
    proofread: "rule_proofread",
    format: "rule_format",
    tw2s: "rule_tw2s",
    hk2s: "rule_hk2s",
    t2s: "rule_t2s",
    s2tw: "rule_s2tw",
    s2hk: "rule_s2hk",
    s2t: "rule_s2t",
  };

  const state = {
    mode: "proofread",           // "proofread" | "format" | "t2s" | "s2t"
    lastConvertDir: "s2t",       // 合并为「简繁互转」后记住上次方向
    health: "loading",           // "loading" | "ready" | "error"
    activated: false,
    actChecked: false,
    blogUrl: "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker",
    onboardBlogUrl: "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker",
    aboutBlogUrl: "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker",
    tutorialUrl: "https://cineloom365.com/articledetail.html?slug=hanproof-offline-guide",
    githubUrl: "https://github.com/cineloom365/hanproof-offline-releases",
    updateDownloadUrl: "",
    updatePatchInfo: null,
    updatePatchPath: "",
    settings: {
      ui_language: "zh-CN",
      theme: "system",
      font_size: 15,
      default_docx_export: "comment",
      preserve_line_ending: true,
      warn_gbk_to_hant_utf8: true,
      default_s2t_rule: "s2hk",
      default_t2s_rule: "hk2s",
      remember_convert_rule: false,
      sync_scroll: true,
    },
    currentT2sRule: "hk2s",
    currentS2tRule: "s2hk",
    doc: null,                   // parse_doc 返回对象
    sourcePath: null,
    modified: false,
    ruleChosenForDoc: false,     // 简中校对文档标记
    proofIssues: [],
    proofModeEditing: true,
    acceptedProofItems: [],
    // 「简繁互转」完全独立工作区（不与简中校对共享文档）
    convDoc: null,
    convSourcePath: null,
    convSourceText: "",
    convEditing: true,
    convRuleChosen: false,
    convertResult: null,         // { source_blocks, target_blocks, html_lang, review_items }
    mixedItems: [],
    convIgnoredIds: new Set(),
    convResolvedIds: new Set(),
    ignoredIds: new Set(),
    resolvedIds: new Set(),
    activeFilter: "all",
    activeItemId: null,
    activeBubbleItem: null,
    pendingMode: null,
    pendingModalRule: "s2hk",
    undoStack: [],
    redoStack: [],
    activeDictSub: "whitelist",
    dictCache: null,
    lastAddedDict: null,
    isSyncScrolling: false,
    enhStatus: { installed: false, enabled: false, llama_runtime_found: false, pack_meta: null },
    enhMode: "verify",
    tabs: [],
    activeTabId: null,
    nextTabSeq: 1,
    activePaneId: "proofRender",
    fmtView: "visual",
    richHtml: "",
    richDirty: false,
    richUndoStack: [],
    richRedoStack: [],
    richOriginHtml: "",
  };

  let richCtrl = null;
  let richTypingTimer = null;
  let lastRichRawSnapshot = "";
  let convInputTimer = null;
  let proofBusy = false;
  let busyLocked = false;
  let busyDelayTimer = null;
  let proofAbortCtrl = null;
  let activeProofJobId = null;
  let proofCancelledByUser = false;
  let onboardUserDismissed = false;
  let enhLoadingPollTimer = null;
  let lastEnhDownloadStatus = "idle";
  let progressTimer = null;
  let progressDelayTimer = null;
  let tabContextTargetId = null;
  let editingTabId = null;
  let confirmResolver = null;

  function showConfirmModal(opts) {
    const o = typeof opts === "string" ? { message: opts } : (opts || {});
    $("confirmTitle").textContent = o.title || t("confirm_title");
    $("confirmMessage").textContent = o.message || "";
    $("btnConfirmOk").textContent = o.okText || t("btn_ok");
    $("btnConfirmCancel").textContent = o.cancelText || t("btn_cancel");
    $("btnConfirmCancel").classList.toggle("hidden", o.showCancel === false);
    $("confirmModal").classList.remove("hidden");
    return new Promise((resolve) => {
      confirmResolver = resolve;
    });
  }

  function resolveConfirmModal(result) {
    $("confirmModal").classList.add("hidden");
    const r = confirmResolver;
    confirmResolver = null;
    if (r) r(Boolean(result));
  }

  function isFormatMode() {
    return state.mode === "format";
  }

  function isConvertMode() {
    return state.mode === "s2t" || state.mode === "t2s";
  }

  function getNextUntitledNumber() {
    const used = new Set();
    state.tabs.forEach((tb) => {
      if (tb.untitledNum) used.add(tb.untitledNum);
    });
    let n = 1;
    while (used.has(n)) n++;
    return n;
  }

  function getTabDisplayTitle(tab, isCurrent) {
    if (tab && tab.customTitle && tab.customTitle.trim()) return tab.customTitle.trim();
    const docObj = isCurrent ? state.doc : tab.doc;
    const srcPath = isCurrent ? state.sourcePath : tab.sourcePath;
    if (srcPath && docObj && docObj.file_name) return docObj.file_name;
    if (docObj && docObj.file_name && docObj.file_name !== "clipboard.txt") return docObj.file_name;
    return t("doc_untitled_num", { n: tab.untitledNum || 1 });
  }

  function createEmptyTabData(mode) {
    const id = `tab-${state.nextTabSeq++}`;
    const untitledNum = getNextUntitledNumber();
    return {
      id,
      untitledNum,
      customTitle: "",
      doc: null,
      sourcePath: null,
      modified: false,
      mode: mode || "proofread",
      lastConvertDir: state.lastConvertDir || "s2t",
      ruleChosenForDoc: false,
      currentT2sRule: state.settings.default_t2s_rule || "hk2s",
      currentS2tRule: state.settings.default_s2t_rule || "s2hk",
      proofIssues: [],
      proofModeEditing: true,
      editorText: "",
      acceptedProofItems: [],
      convertResult: null,
      mixedItems: [],
      ignoredIds: new Set(),
      resolvedIds: new Set(),
      activeFilter: "all",
      activeItemId: null,
      undoStack: [],
      redoStack: [],
      scrollProof: 0,
      scrollSrc: 0,
      scrollTgt: 0,
      scrollList: 0,
      fmtView: "visual",
      richHtml: "",
      richDirty: false,
      richUndoStack: [],
      richRedoStack: [],
      richOriginHtml: "",
    };
  }

  function saveActiveTabState() {
    const tab = state.tabs.find((x) => x.id === state.activeTabId);
    if (!tab) return;
    tab.doc = state.doc;
    tab.sourcePath = state.sourcePath;
    tab.modified = state.modified;
    tab.mode = state.mode;
    tab.lastConvertDir = state.lastConvertDir || "s2t";
    tab.ruleChosenForDoc = state.ruleChosenForDoc;
    tab.currentT2sRule = state.currentT2sRule;
    tab.currentS2tRule = state.currentS2tRule;
    tab.proofIssues = state.proofIssues;
    tab.proofModeEditing = state.proofModeEditing;
    tab.editorText = $("proofEditor").value || "";
    tab.acceptedProofItems = state.acceptedProofItems;
    tab.convertResult = state.convertResult;
    tab.mixedItems = state.mixedItems;
    tab.ignoredIds = new Set(state.ignoredIds);
    tab.resolvedIds = new Set(state.resolvedIds);
    tab.activeFilter = state.activeFilter;
    tab.activeItemId = state.activeItemId;
    tab.undoStack = state.undoStack.slice();
    tab.redoStack = state.redoStack.slice();
    tab.scrollProof = $("proofRender").scrollTop;
    tab.scrollSrc = $("srcRender").scrollTop;
    tab.scrollTgt = $("tgtRender").scrollTop;
    tab.scrollList = $("reviewList").scrollTop;
    tab.fmtView = state.fmtView || "visual";
    tab.richHtml = state.richHtml || "";
    tab.richDirty = Boolean(state.richDirty);
    tab.richUndoStack = (state.richUndoStack || []).slice();
    tab.richRedoStack = (state.richRedoStack || []).slice();
    tab.richOriginHtml = state.richOriginHtml || "";
  }

  function loadTabState(tab) {
    state.activeTabId = tab.id;
    state.doc = tab.doc;
    state.sourcePath = tab.sourcePath;
    state.modified = tab.modified;
    state.mode = tab.mode || "proofread";
    state.lastConvertDir = tab.lastConvertDir || "s2t";
    state.ruleChosenForDoc = tab.ruleChosenForDoc;
    state.currentT2sRule = tab.currentT2sRule || state.settings.default_t2s_rule || "hk2s";
    state.currentS2tRule = tab.currentS2tRule || state.settings.default_s2t_rule || "s2hk";
    state.proofIssues = tab.proofIssues || [];
    state.proofModeEditing = tab.proofModeEditing !== false;
    $("proofEditor").value = tab.editorText || "";
    state.acceptedProofItems = tab.acceptedProofItems || [];
    state.convertResult = tab.convertResult || null;
    state.mixedItems = tab.mixedItems || [];
    state.ignoredIds = new Set(tab.ignoredIds || []);
    state.resolvedIds = new Set(tab.resolvedIds || []);
    state.activeFilter = tab.activeFilter || "all";
    state.activeItemId = tab.activeItemId || null;
    state.undoStack = (tab.undoStack || []).slice();
    state.redoStack = (tab.redoStack || []).slice();
    state.fmtView = tab.fmtView || "visual";
    state.richHtml = tab.richHtml || "";
    state.richDirty = Boolean(tab.richDirty);
    state.richUndoStack = (tab.richUndoStack || []).slice();
    state.richRedoStack = (tab.richRedoStack || []).slice();
    state.richOriginHtml = tab.richOriginHtml || "";
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    lastRichRawSnapshot = state.richHtml || "";
    if (state.mode === "format" && window.RichEditor) {
      const ctrl = ensureRichController();
      if (ctrl) {
        ctrl.setEditorHtml(state.richHtml);
        ctrl.setHtmlSource(state.richHtml);
        ctrl.renderPreview(state.richHtml, "###NextPage###");
      }
    }
    closeBubble();
    renderWorkspace();
    $("proofRender").scrollTop = tab.scrollProof || 0;
    $("srcRender").scrollTop = tab.scrollSrc || 0;
    $("tgtRender").scrollTop = tab.scrollTgt || 0;
    $("reviewList").scrollTop = tab.scrollList || 0;
  }

  function ensureInitialTab() {
    if (!state.tabs.length) {
      const tab = createEmptyTabData("proofread");
      state.tabs.push(tab);
      state.activeTabId = tab.id;
    }
  }

  function openNewBlankTab() {
    ensureInitialTab();
    saveActiveTabState();
    const newTab = createEmptyTabData("proofread");
    state.tabs.push(newTab);
    loadTabState(newTab);
    $("proofEditor").focus();
  }

  function switchTab(tabId) {
    if (tabId === state.activeTabId) return;
    const target = state.tabs.find((x) => x.id === tabId);
    if (!target) return;
    saveActiveTabState();
    loadTabState(target);
  }

  async function closeTab(tabId) {
    const idx = state.tabs.findIndex((x) => x.id === tabId);
    if (idx < 0) return;
    const tab = state.tabs[idx];
    const isCurrent = tabId === state.activeTabId;
    const isModified = isCurrent ? state.modified : tab.modified;
    if (isModified) {
      const ok = await showConfirmModal({ message: t("confirm_close_tab") });
      if (!ok) return;
    }
    if (state.tabs.length === 1) {
      state.tabs = [];
      const fresh = createEmptyTabData("proofread");
      state.tabs = [fresh];
      loadTabState(fresh);
      return;
    }
    if (isCurrent) saveActiveTabState();
    state.tabs.splice(idx, 1);
    if (isCurrent) {
      const nextTab = state.tabs[Math.min(idx, state.tabs.length - 1)];
      loadTabState(nextTab);
    } else {
      renderDocTabBar();
    }
  }

  function closeTabContextMenu() {
    const menu = $("tabContextMenu");
    if (menu) menu.classList.add("hidden");
    tabContextTargetId = null;
  }

  function openTabContextMenu(tabId, x, y) {
    const menu = $("tabContextMenu");
    if (!menu) return;
    tabContextTargetId = tabId;
    const idx = state.tabs.findIndex((t) => t.id === tabId);
    const hasLeft = idx > 0;
    const hasRight = idx >= 0 && idx < state.tabs.length - 1;
    const hasOther = state.tabs.length > 1;
    menu.querySelector('[data-tab-act="close_left"]').disabled = !hasLeft;
    menu.querySelector('[data-tab-act="close_right"]').disabled = !hasRight;
    menu.querySelector('[data-tab-act="close_other"]').disabled = !hasOther;
    menu.classList.remove("hidden");
    const mw = menu.offsetWidth || 160;
    const mh = menu.offsetHeight || 190;
    menu.style.left = `${Math.min(window.innerWidth - mw - 10, Math.max(8, x))}px`;
    menu.style.top = `${Math.min(window.innerHeight - mh - 10, Math.max(8, y))}px`;
  }

  async function runTabAction(action, targetTabId) {
    closeTabContextMenu();
    saveActiveTabState();
    const tid = targetTabId || state.activeTabId;
    const idx = state.tabs.findIndex((x) => x.id === tid);
    if (idx < 0 && action !== "close_all") return;

    let toRemove = [];
    if (action === "rename") {
      startRenameTab(tid);
      return;
    }
    if (action === "close_cur") {
      await closeTab(tid);
      return;
    }
    if (action === "close_other") {
      toRemove = state.tabs.filter((x) => x.id !== tid);
    } else if (action === "close_left") {
      toRemove = state.tabs.slice(0, idx);
    } else if (action === "close_right") {
      toRemove = state.tabs.slice(idx + 1);
    } else if (action === "close_all") {
      toRemove = state.tabs.slice();
    }
    if (!toRemove.length) return;

    const dirtyCount = toRemove.filter((x) => x.modified).length;
    if (dirtyCount > 0) {
      const ok = await showConfirmModal({
        message: t("confirm_close_multi", { n: dirtyCount }),
      });
      if (!ok) return;
    }

    if (action === "close_all") {
      state.tabs = [];
      const fresh = createEmptyTabData("proofread");
      state.tabs = [fresh];
      loadTabState(fresh);
      return;
    }

    const removeIds = new Set(toRemove.map((x) => x.id));
    state.tabs = state.tabs.filter((x) => !removeIds.has(x.id));
    if (!state.tabs.length) {
      state.tabs = [];
      const fresh = createEmptyTabData("proofread");
      state.tabs = [fresh];
      loadTabState(fresh);
      return;
    }
    const activeAlive = state.tabs.find((x) => x.id === state.activeTabId);
    if (activeAlive) {
      renderDocTabBar();
    } else {
      loadTabState(state.tabs[Math.min(Math.max(0, idx), state.tabs.length - 1)]);
    }
  }

  function updateTabScrollButtons() {
    const list = $("docTabList");
    const leftBtn = $("btnTabScrollLeft");
    const rightBtn = $("btnTabScrollRight");
    if (!list || !leftBtn || !rightBtn) return;
    const maxScroll = Math.max(0, list.scrollWidth - list.clientWidth);
    leftBtn.disabled = list.scrollLeft <= 1;
    rightBtn.disabled = maxScroll <= 1 || list.scrollLeft >= maxScroll - 1;
  }

  function scrollDocTabList(delta) {
    const list = $("docTabList");
    if (!list) return;
    list.scrollBy({ left: delta, behavior: "smooth" });
    setTimeout(updateTabScrollButtons, 220);
  }

  function startRenameTab(tabId) {
    if (!state.tabs.some((x) => x.id === tabId)) return;
    editingTabId = tabId;
    renderDocTabBar();
  }

  function commitRenameTab(tabId, newVal) {
    const tab = state.tabs.find((x) => x.id === tabId);
    editingTabId = null;
    if (tab) {
      tab.customTitle = String(newVal || "").trim();
    }
    renderDocTabBar();
  }

  function renderDocTabBar() {
    const list = $("docTabList");
    if (!list) return;
    ensureInitialTab();
    list.innerHTML = "";
    let activeEl = null;
    state.tabs.forEach((tab) => {
      const isCurrent = tab.id === state.activeTabId;
      const isEditing = tab.id === editingTabId;
      const mod = isCurrent ? state.modified : tab.modified;
      const title = getTabDisplayTitle(tab, isCurrent);

      const el = document.createElement("div");
      el.className = `doc-tab${isCurrent ? " active" : ""}`;
      el.title = isEditing ? "" : `${title}（${t("tab_rename_hint")}）`;
      if (isCurrent) activeEl = el;

      if (mod) {
        const dot = document.createElement("span");
        dot.className = "doc-tab-dot";
        el.appendChild(dot);
      }

      if (isEditing) {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "doc-tab-rename-input";
        inp.value = title;
        inp.maxLength = 60;
        let finished = false;
        const finish = (save) => {
          if (finished) return;
          finished = true;
          if (save) commitRenameTab(tab.id, inp.value);
          else {
            editingTabId = null;
            renderDocTabBar();
          }
        };
        inp.addEventListener("click", (ev) => ev.stopPropagation());
        inp.addEventListener("dblclick", (ev) => ev.stopPropagation());
        inp.addEventListener("keydown", (ev) => {
          ev.stopPropagation();
          if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
          else if (ev.key === "Escape") { ev.preventDefault(); finish(false); }
        });
        inp.addEventListener("blur", () => finish(true));
        el.appendChild(inp);
        setTimeout(() => { inp.focus(); inp.select(); }, 0);
      } else {
        const span = document.createElement("span");
        span.className = "doc-tab-title";
        span.textContent = title;
        span.addEventListener("dblclick", (ev) => {
          ev.stopPropagation();
          startRenameTab(tab.id);
        });
        el.appendChild(span);
      }

      const closeBtn = document.createElement("button");
      closeBtn.className = "doc-tab-close";
      closeBtn.textContent = "×";
      closeBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        closeTab(tab.id);
      });
      el.appendChild(closeBtn);

      el.addEventListener("click", () => {
        if (!isEditing) switchTab(tab.id);
      });
      el.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        openTabContextMenu(tab.id, ev.clientX, ev.clientY);
      });
      list.appendChild(el);
    });
    if (activeEl && activeEl.scrollIntoView) {
      activeEl.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    requestAnimationFrame(updateTabScrollButtons);
  }

  function selectActivePaneText() {
    if (isFormatMode()) {
      if (state.fmtView === "html") {
        $("richHtmlSource").focus();
        $("richHtmlSource").select();
        return;
      }
      const el = state.fmtView === "preview" ? $("richPreview") : $("richEditor");
      const range = document.createRange();
      range.selectNodeContents(el);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      return;
    }
    if (isConvertMode() && state.convEditing) {
      $("convSrcInput").focus();
      $("convSrcInput").select();
      return;
    }
    if (state.mode === "proofread" && state.proofModeEditing) {
      $("proofEditor").focus();
      $("proofEditor").select();
      return;
    }
    let paneEl = null;
    if (state.mode === "proofread") {
      paneEl = $("proofRender");
    } else if (state.activePaneId === "srcRender") {
      paneEl = $("srcRender");
    } else {
      paneEl = $("tgtRender");
    }
    if (!paneEl) return;
    const range = document.createRange();
    range.selectNodeContents(paneEl);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  const $ = (id) => document.getElementById(id);
  const t = (k, v) => window.I18N.t(k, v);

  function showToast(msg, ms) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), ms || 2800);
  }

  function snapshotState() {
    return JSON.stringify({
      doc: state.doc,
      proofIssues: state.proofIssues,
      acceptedProofItems: state.acceptedProofItems,
      convertResult: state.convertResult,
      mixedItems: state.mixedItems,
      ignoredIds: Array.from(state.ignoredIds),
      resolvedIds: Array.from(state.resolvedIds),
    });
  }

  function pushUndo() {
    state.undoStack.push(snapshotState());
    if (state.undoStack.length > 40) state.undoStack.shift();
    state.redoStack = [];
    state.modified = true;
    updateDocMeta();
  }

  function restoreSnapshot(raw) {
    const s = JSON.parse(raw);
    state.doc = s.doc;
    state.proofIssues = s.proofIssues;
    state.acceptedProofItems = s.acceptedProofItems;
    state.convertResult = s.convertResult;
    state.mixedItems = s.mixedItems;
    state.ignoredIds = new Set(s.ignoredIds);
    state.resolvedIds = new Set(s.resolvedIds);
    renderWorkspace();
  }

  function undo() {
    if (!state.undoStack.length) return;
    state.redoStack.push(snapshotState());
    restoreSnapshot(state.undoStack.pop());
  }

  function redo() {
    if (!state.redoStack.length) return;
    state.undoStack.push(snapshotState());
    restoreSnapshot(state.redoStack.pop());
  }

  function countChars(blocks) {
    if (isFormatMode() && window.RichEditor) {
      return window.RichEditor.htmlToPlainText(state.richHtml || "").replace(/\s/g, "").length;
    }
    if (isConvertMode()) {
      if (state.convEditing) return ($("convSrcInput").value || "").replace(/\s/g, "").length;
      if (state.convDoc && state.convDoc.blocks) {
        return state.convDoc.blocks.reduce((acc, b) => acc + String(b.raw_text || "").replace(/\s/g, "").length, 0);
      }
      return 0;
    }
    if (!blocks) {
      return ($("proofEditor").value || "").replace(/\s/g, "").length;
    }
    return blocks.reduce((acc, b) => acc + (String(b.raw_text || "").replace(/\s/g, "").length), 0);
  }

  function getActiveRule() {
    if (state.mode === "t2s") return state.currentT2sRule;
    if (state.mode === "s2t") return state.currentS2tRule;
    if (state.mode === "format") return "format";
    return "proofread";
  }

  function updateThemeAndFont() {
    document.documentElement.setAttribute("data-theme", state.settings.theme || "system");
    document.documentElement.style.setProperty("--font-size", `${state.settings.font_size || 15}px`);
    document.querySelectorAll(".theme-opt").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-theme-val") === state.settings.theme);
    });
    $("rngFontSize").value = String(state.settings.font_size || 15);
    $("lblFontSizeVal").textContent = `${state.settings.font_size || 15} px`;
  }

  function updateActivationUI() {
    const aboutBadge = $("aboutActBadge");
    const aboutActRow = $("aboutActRow");
    const aboutBlogBtn = $("aboutBlogBtn");
    const aboutActMsg = $("aboutActMsg");
    const footerLink = $("statusUnactivated");
    const footerSep = $("statusUnactSep");

    // 激活状态尚未从后端确认前保持隐藏，避免已激活用户重开软件后闪现输入框与按钮
    if (!state.actChecked) {
      if (aboutBadge) aboutBadge.classList.add("hidden");
      if (aboutActRow) aboutActRow.classList.add("hidden");
      if (aboutBlogBtn) aboutBlogBtn.classList.add("hidden");
      if (aboutActMsg) {
        aboutActMsg.textContent = "";
        aboutActMsg.classList.add("hidden");
      }
      if (footerLink) footerLink.classList.add("hidden");
      if (footerSep) footerSep.classList.add("hidden");
      window.LocalAPI.setWindowTitle(t("app_title"));
      return;
    }

    if (state.activated) {
      if (aboutBadge) {
        aboutBadge.className = "status-badge activated";
        aboutBadge.textContent = t("badge_activated");
      }
      if (aboutActRow) aboutActRow.classList.add("hidden");
      if (aboutBlogBtn) aboutBlogBtn.classList.add("hidden");
      if (aboutActMsg) {
        aboutActMsg.textContent = "";
        aboutActMsg.classList.add("hidden");
      }
      if (footerLink) footerLink.classList.add("hidden");
      if (footerSep) footerSep.classList.add("hidden");
      window.LocalAPI.setWindowTitle(t("app_title"));
    } else {
      if (aboutBadge) {
        aboutBadge.className = "status-badge unactivated";
        aboutBadge.textContent = t("badge_unactivated");
      }
      if (aboutActRow) aboutActRow.classList.remove("hidden");
      if (aboutBlogBtn) aboutBlogBtn.classList.remove("hidden");
      if (footerLink) footerLink.classList.remove("hidden");
      if (footerSep) footerSep.classList.remove("hidden");
      window.LocalAPI.setWindowTitle(`${t("app_title")}（${t("badge_unactivated")}）`);
    }
  }

  function updateDocMeta() {
    renderDocTabBar();
  }

  function getBaseModelDisplayName() {
    const bm = state.enhStatus && state.enhStatus.base_model;
    return (bm && (bm.name || bm.id)) || "macbert4csc-v1";
  }

  function getEnhDisplayName() {
    const st = state.enhStatus || {};
    if (Array.isArray(st.packs)) {
      const active = st.packs.find((p) => p.enabled);
      if (active && active.file_name) return String(active.file_name).replace(/\.gguf$/i, "");
      return "";
    }
    const fn = st.enabled && st.pack_meta && st.pack_meta.file_name;
    return fn ? String(fn).replace(/\.gguf$/i, "") : "";
  }

  function updateStatusBar() {
    const chars = countChars(state.doc ? state.doc.blocks : null);
    $("statusChars").textContent = t("status_chars", { n: chars });

    const deepBtn = $("btnDeepProofread");
    const enhName = getEnhDisplayName();
    const baseName = getBaseModelDisplayName();
    const enhReady = Boolean(state.enhStatus && state.enhStatus.installed && state.enhStatus.enabled && enhName);
    const curEnhMode = state.enhMode === "full" ? "full" : "verify";
    const modeLabel = t(curEnhMode === "verify" ? "mode_short_verify" : "mode_short_full");
    if (deepBtn) {
      deepBtn.title = enhReady ? `${modeLabel} · ${enhName}` : "";
    }

    if (state.health === "loading") {
      $("healthDot").className = "dot loading";
      $("healthText").textContent = t("status_loading");
      $("healthText").title = "";
      $("statusEnhMode").textContent = "";
      $("statusEnhMode").classList.add("hidden");
      $("statusEnhModeSep").classList.add("hidden");
      $("statusCount").textContent = "";
      $("statusCount").classList.add("hidden");
      $("statusCountSep").classList.add("hidden");
    } else if (state.health === "error") {
      $("healthDot").className = "dot err";
      $("healthText").textContent = t("status_error");
      $("healthText").title = "";
      $("statusEnhMode").textContent = "";
      $("statusEnhMode").classList.add("hidden");
      $("statusEnhModeSep").classList.add("hidden");
      $("statusCount").textContent = "";
      $("statusCount").classList.add("hidden");
      $("statusCountSep").classList.add("hidden");
    } else if (state.health === "model_missing") {
      $("healthDot").className = "dot err";
      $("healthText").textContent = t("status_model_missing");
      $("healthText").title = "";
      $("statusEnhMode").textContent = "";
      $("statusEnhMode").classList.add("hidden");
      $("statusEnhModeSep").classList.add("hidden");
      $("statusCount").textContent = "";
      $("statusCount").classList.add("hidden");
      $("statusCountSep").classList.add("hidden");
    } else {
      $("healthDot").className = "dot ok";
      if (enhReady) {
        const enhModeFullLabel = t(curEnhMode === "verify" ? "enh_mode_verify" : "enh_mode_full");
        $("statusEnhMode").textContent = t("status_enh_mode_fmt", { mode: enhModeFullLabel });
        $("statusEnhMode").classList.remove("hidden");
        $("statusEnhModeSep").classList.remove("hidden");
        $("healthText").textContent = `${t("status_ready")}：${enhName}`;
        $("healthText").title = `${state.enhStatus.pack_meta.file_name}（${modeLabel}） · ${t("enh_base_tag")}：${baseName}`;
      } else {
        $("statusEnhMode").textContent = "";
        $("statusEnhMode").classList.add("hidden");
        $("statusEnhModeSep").classList.add("hidden");
        $("healthText").textContent = `${t("status_ready")}：${baseName}`;
        $("healthText").title = `${baseName}（${t("enh_base_tag")}）`;
      }
      const activeItems = getVisibleReviewItems();
      if (isFormatMode()) {
        $("statusCount").textContent = "";
        $("statusCount").classList.add("hidden");
        $("statusCountSep").classList.add("hidden");
      } else {
        $("statusCount").classList.remove("hidden");
        $("statusCountSep").classList.remove("hidden");
        $("statusCount").textContent =
          state.mode === "proofread"
            ? t("status_proof_issues", { n: activeItems.length })
            : t("status_convert_issues", { n: activeItems.length });
      }
    }
    updateActivationUI();
  }

  function getItemId(item, idx) {
    if (item._uid) return item._uid;
    item._uid = `${item.block_id}:${item.start ?? item.source_start}:${item.type || item.category || "x"}:${idx}`;
    return item._uid;
  }

  function getAllCurrentItems() {
    if (state.mode === "proofread") {
      return state.proofIssues.map((it, idx) => Object.assign({ _uid: getItemId(it, idx), _kind: "proof" }, it));
    }
    const items = (state.convertResult ? state.convertResult.review_items : []).map((it, idx) =>
      Object.assign({ _uid: getItemId(it, idx), _kind: "convert" }, it)
    );
    const mixed = state.mixedItems.map((it, idx) =>
      Object.assign(
        {
          _uid: `mixed:${it.block_id}:${it.start}:${idx}`,
          _kind: "mixed",
          type: "mixed",
          target_start: it.start,
          target_end: it.end,
          source_start: it.start,
          source_end: it.end,
          note: it.reason,
        },
        it
      )
    );
    return items.concat(mixed);
  }

  function isProofIssueStillValid(it) {
    if (!state.doc || !Array.isArray(state.doc.blocks)) return true;
    const blk = state.doc.blocks.find((b) => b.block_id === it.block_id);
    if (!blk) return false;
    const text = String(blk.check_text || blk.raw_text || "");
    if (it.start < 0 || it.end <= it.start || it.end > text.length) return false;
    // 若正文已被修改（例如「额」已替换为「格」），立即剔除过期提示，杜绝“已改仍报错”
    return text.slice(it.start, it.end) === String(it.original || "");
  }

  function getVisibleReviewItems() {
    const ign = isConvertMode() ? state.convIgnoredIds : state.ignoredIds;
    const res = isConvertMode() ? state.convResolvedIds : state.resolvedIds;
    return getAllCurrentItems().filter((it) => {
      if (ign.has(it._uid) || res.has(it._uid)) return false;
      if (state.mode === "proofread" && !isProofIssueStillValid(it)) return false;
      return true;
    });
  }

  function matchesProofFilter(item, filterId) {
    if (filterId === "all") return true;
    if (filterId === "idiom") return item.category === "idiom";
    if (filterId === "typo") return item.category !== "idiom" && item.level === "high";
    if (filterId === "suggestion") return item.category !== "idiom" && item.level === "low";
    return true;
  }

  function getFilteredItems() {
    const items = getVisibleReviewItems();
    if (state.activeFilter === "all") return items;
    if (state.mode === "proofread") {
      return items.filter((i) => matchesProofFilter(i, state.activeFilter));
    }
    if (state.activeFilter === "regional") return items.filter((i) => i.type === "regional_term");
    if (state.activeFilter === "protected") return items.filter((i) => i.type === "protected_term");
    if (state.activeFilter === "multi") return items.filter((i) => i.type === "one_to_many" || i.type === "multi_to_one");
    if (state.activeFilter === "mixed") return items.filter((i) => i.type === "mixed");
    return items;
  }

  function updateRuleDropdown() {
    const wrap = $("ruleDropdownWrap");
    if (wrap) wrap.classList.toggle("hidden", !isConvertMode());
    const menu = $("ruleMenu");
    if (!isConvertMode()) {
      menu.classList.add("hidden");
      menu.innerHTML = "";
      return;
    }

    const rule = getActiveRule();
    $("ruleTriggerText").textContent = t(RULE_LABELS[rule]);
    menu.innerHTML = "";

    const groups = [
      { title: t("mode_s2t"), dir: "s2t", items: ["s2tw", "s2hk", "s2t"] },
      { title: t("mode_t2s"), dir: "t2s", items: ["tw2s", "hk2s", "t2s"] },
    ];
    groups.forEach((grp, gIdx) => {
      if (gIdx > 0) {
        const sep = document.createElement("div");
        sep.className = "rule-menu-sep";
        menu.appendChild(sep);
      }
      const lbl = document.createElement("div");
      lbl.className = "rule-menu-group-label";
      lbl.textContent = grp.title;
      menu.appendChild(lbl);
      grp.items.forEach((opt) => {
        const btn = document.createElement("button");
        btn.className = `rule-menu-item${opt === rule ? " active" : ""}`;
        btn.innerHTML = `<span>${t(RULE_LABELS[opt])}</span>${opt === rule ? "<span>✓</span>" : ""}`;
        btn.addEventListener("click", async () => {
          menu.classList.add("hidden");
          state.mode = grp.dir;
          state.lastConvertDir = grp.dir;
          if (grp.dir === "t2s") state.currentT2sRule = opt;
          else state.currentS2tRule = opt;
          state.convRuleChosen = true;
          state.activeFilter = "all";
          renderWorkspace();
          await runConvert();
        });
        menu.appendChild(btn);
      });
    });
  }

  function renderFilterPills() {
    const el = $("filterPills");
    el.innerHTML = "";
    const allVis = getVisibleReviewItems();
    const pills =
      state.mode === "proofread"
        ? [
            { id: "all", label: `${t("filter_all")} (${allVis.length})` },
            { id: "typo", label: `${t("filter_typo")} (${allVis.filter((i) => matchesProofFilter(i, "typo")).length})` },
            { id: "idiom", label: `${t("filter_idiom")} (${allVis.filter((i) => matchesProofFilter(i, "idiom")).length})` },
            { id: "suggestion", label: `${t("filter_suggestion")} (${allVis.filter((i) => matchesProofFilter(i, "suggestion")).length})` },
          ]
        : state.mode === "t2s"
        ? [
            { id: "all", label: t("filter_all") },
            { id: "regional", label: t("filter_regional") },
            { id: "protected", label: t("filter_protected") },
            { id: "mixed", label: t("filter_mixed") },
          ]
        : [
            { id: "all", label: t("filter_all") },
            { id: "multi", label: t("filter_multi") },
            { id: "regional", label: t("filter_regional") },
            { id: "protected", label: t("filter_protected") },
            { id: "mixed", label: t("filter_mixed") },
          ];
    pills.forEach((p) => {
      const b = document.createElement("button");
      b.className = `pill${state.activeFilter === p.id ? " active" : ""}`;
      b.textContent = p.label;
      b.addEventListener("click", () => {
        state.activeFilter = p.id;
        renderFilterPills();
        renderReviewList();
      });
      el.appendChild(b);
    });
  }

  function appendMarkedText(container, text, spans, onClickSpan) {
    if (!spans || !spans.length) {
      container.textContent = text;
      return;
    }
    const sorted = spans
      .filter((s) => s.start >= 0 && s.end > s.start && s.end <= text.length)
      .sort((a, b) => a.start - b.start);
    let cursor = 0;
    sorted.forEach((sp) => {
      if (sp.start < cursor) return;
      if (sp.start > cursor) {
        container.appendChild(document.createTextNode(text.slice(cursor, sp.start)));
      }
      const spanEl = document.createElement("span");
      spanEl.className = sp.className;
      spanEl.textContent = text.slice(sp.start, sp.end);
      spanEl.dataset.uid = sp.item._uid;
      if (sp.item._uid === state.activeItemId) spanEl.classList.add("active-hl");
      if (onClickSpan) {
        spanEl.addEventListener("click", (ev) => {
          ev.stopPropagation();
          onClickSpan(sp.item, spanEl);
        });
      }
      container.appendChild(spanEl);
      cursor = sp.end;
    });
    if (cursor < text.length) {
      container.appendChild(document.createTextNode(text.slice(cursor)));
    }
  }

  function renderProofreadPane() {
    const editor = $("proofEditor");
    const viewer = $("proofRender");
    const richToolbar = $("richToolbar");
    const richEditor = $("richEditor");
    const richHtmlSource = $("richHtmlSource");
    const richPreview = $("richPreview");
    const richFooter = $("richFooterBar");
    const hdrActions = $("proofHeaderActions");
    const editTools = $("proofEditTools");
    const proofEditBtn = $("btnProofEdit");
    const richHistory = $("richHeaderHistory");
    const isFmt = isFormatMode();
    if (hdrActions) hdrActions.classList.toggle("hidden", isFmt);
    if (editTools) editTools.classList.toggle("hidden", isFmt);
    if (proofEditBtn) proofEditBtn.classList.toggle("hidden", isFmt || state.proofModeEditing || !state.doc);
    if (richHistory) richHistory.classList.toggle("hidden", !isFmt);
    const cleanBtn = $("btnCleanHtml");
    if (cleanBtn) cleanBtn.classList.toggle("hidden", !isFmt);
    updateRichHistoryButtons();

    if (isFmt) {
      editor.classList.add("hidden");
      viewer.classList.add("hidden");
      richToolbar.classList.remove("hidden");
      richFooter.classList.remove("hidden");
      richEditor.classList.toggle("hidden", state.fmtView !== "visual");
      richHtmlSource.classList.toggle("hidden", state.fmtView !== "html");
      richPreview.classList.toggle("hidden", state.fmtView !== "preview");
      document.querySelectorAll(".rich-view-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.fmtView === state.fmtView);
      });
      return;
    }

    richToolbar.classList.add("hidden");
    richFooter.classList.add("hidden");
    richEditor.classList.add("hidden");
    richHtmlSource.classList.add("hidden");
    richPreview.classList.add("hidden");

    if (state.proofModeEditing || !state.doc) {
      editor.classList.remove("hidden");
      viewer.classList.add("hidden");
      return;
    }

    editor.classList.add("hidden");
    viewer.classList.remove("hidden");
    const prevScroll = viewer.scrollTop;
    viewer.innerHTML = "";

    const byBlock = new Map();
    getVisibleReviewItems().forEach((item) => {
      if (!byBlock.has(item.block_id)) byBlock.set(item.block_id, []);
      byBlock.get(item.block_id).push({
        start: item.start,
        end: item.end,
        className: `mark ${item.level === "high" ? "high" : "low"}`,
        item,
      });
    });

    state.doc.blocks.forEach((blk, idx) => {
      const row = document.createElement("div");
      row.className = `doc-line${blk.skip_check ? " skipped" : ""}`;
      row.dataset.blockId = String(blk.block_id);
      const ln = document.createElement("span");
      ln.className = "line-num";
      ln.textContent = String(idx + 1);
      const content = document.createElement("span");
      content.className = "line-content";
      appendMarkedText(content, String(blk.check_text || blk.raw_text || ""), byBlock.get(blk.block_id), openBubble);
      row.appendChild(ln);
      row.appendChild(content);
      viewer.appendChild(row);
    });
    viewer.scrollTop = prevScroll;
  }

  function getConvertPaneTitles() {
    if (state.mode === "t2s") {
      const srcKey =
        state.currentT2sRule === "hk2s"
          ? "pane_src_trad_hk"
          : state.currentT2sRule === "t2s"
          ? "pane_src_trad_gen"
          : "pane_src_trad_tw";
      return { src: t(srcKey), tgt: t("pane_tgt_simp"), lang: "zh-CN" };
    }
    const tgtKey =
      state.currentS2tRule === "s2hk"
        ? "pane_tgt_trad_hk"
        : state.currentS2tRule === "s2t"
        ? "pane_tgt_trad_gen"
        : "pane_tgt_trad_tw";
    const lang = state.currentS2tRule === "s2hk" ? "zh-HK" : "zh-TW";
    return { src: t("pane_src_simp"), tgt: t(tgtKey), lang };
  }

  function renderConvertPanes() {
    const srcInput = $("convSrcInput");
    const srcRender = $("srcRender");
    const tgtRender = $("tgtRender");
    const editBtn = $("btnConvEdit");
    const prevSrcScroll = srcRender.scrollTop;
    const prevTgtScroll = tgtRender.scrollTop;
    srcRender.innerHTML = "";
    tgtRender.innerHTML = "";

    // 无论是否已加载文本，立即同步左右地区标题与语言属性
    const titles = getConvertPaneTitles();
    $("srcPaneTitle").textContent = titles.src;
    $("tgtPaneTitle").textContent = titles.tgt;
    tgtRender.setAttribute("lang", (state.convertResult && state.convertResult.html_lang) || titles.lang);

    const editing = Boolean(state.convEditing || !state.convertResult);
    srcInput.classList.toggle("hidden", !editing);
    srcRender.classList.toggle("hidden", editing);
    if (editBtn) editBtn.classList.toggle("hidden", editing);

    if (editing && srcInput.value !== state.convSourceText && document.activeElement !== srcInput) {
      srcInput.value = state.convSourceText || "";
    }

    if (!state.convertResult) {
      $("srcWordCount").textContent = t("pane_word_count", { n: countChars(null) });
      return;
    }

    const srcBlocks = state.convertResult.source_blocks || [];
    const tgtBlocks = state.convertResult.target_blocks || [];
    $("srcWordCount").textContent = t("pane_word_count", { n: countChars(srcBlocks) });

    const srcMap = new Map();
    const tgtMap = new Map();
    getVisibleReviewItems().forEach((item) => {
      let cls = "regional";
      let srcCls = "src-hl-regional";
      if (item.type === "multi_to_one") {
        cls = "poly";
        srcCls = "src-hl-poly";
      } else if (item.type === "protected_term" || item.type === "one_to_many") {
        cls = "protected";
        srcCls = "src-hl-protected";
      } else if (item.type === "mixed") {
        cls = "mixed";
        srcCls = "src-hl-poly";
      }
      if (!srcMap.has(item.block_id)) srcMap.set(item.block_id, []);
      if (!tgtMap.has(item.block_id)) tgtMap.set(item.block_id, []);
      srcMap.get(item.block_id).push({ start: item.source_start, end: item.source_end, className: srcCls, item });
      tgtMap.get(item.block_id).push({ start: item.target_start, end: item.target_end, className: `mark ${cls}`, item });
    });

    srcBlocks.forEach((blk, idx) => {
      const tgt = tgtBlocks[idx] || blk;
      const srcRow = document.createElement("div");
      srcRow.className = `doc-line${blk.skip_convert ? " skipped" : ""}`;
      srcRow.dataset.blockId = String(blk.block_id);
      const sln = document.createElement("span");
      sln.className = "line-num";
      sln.textContent = String(idx + 1);
      const sContent = document.createElement("span");
      sContent.className = "line-content";
      appendMarkedText(sContent, String(blk.check_text || blk.raw_text || ""), srcMap.get(blk.block_id), null);
      srcRow.appendChild(sln);
      srcRow.appendChild(sContent);
      srcRender.appendChild(srcRow);

      const tgtRow = document.createElement("div");
      tgtRow.className = `doc-line${tgt.skip_convert ? " skipped" : ""}`;
      tgtRow.dataset.blockId = String(tgt.block_id);
      const tln = document.createElement("span");
      tln.className = "line-num";
      tln.textContent = String(idx + 1);
      const tContent = document.createElement("span");
      tContent.className = "line-content";
      appendMarkedText(tContent, String(tgt.check_text || tgt.raw_text || ""), tgtMap.get(tgt.block_id), openBubble);
      tgtRow.appendChild(tln);
      tgtRow.appendChild(tContent);
      tgtRender.appendChild(tgtRow);
    });
    srcRender.scrollTop = prevSrcScroll;
    tgtRender.scrollTop = prevTgtScroll;
  }

  function renderReviewList() {
    const list = $("reviewList");
    const prevListScroll = list.scrollTop;
    const items = getFilteredItems();
    $("sideTitle").textContent =
      state.mode === "proofread" ? t("pane_diag_title", { n: items.length }) : t("pane_review_title");
    $("btnSidePrimary").textContent =
      state.mode === "proofread" ? t("btn_apply_high_conf") : t("btn_apply_all_convert");
    $("btnScanMixed").classList.toggle("hidden", state.mode === "proofread");

    list.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.style.cssText = "padding:24px 12px;text-align:center;color:var(--text-muted);font-size:13px;";
      empty.textContent = t("empty_issues");
      list.appendChild(empty);
      return;
    }

    items.forEach((item) => {
      const card = document.createElement("div");
      card.className = `review-card${item._uid === state.activeItemId ? " active" : ""}`;

      let dotColor = "#e53935";
      let tagText = t("filter_typo");
      if (state.mode === "proofread") {
        if (item.category === "idiom") { dotColor = "#fb8c00"; tagText = t("filter_idiom"); }
        else if (item.category === "missing") { dotColor = "#16a34a"; tagText = t("tag_missing"); }
        else if (item.category === "redundant") { dotColor = "#dc2626"; tagText = t("tag_redundant"); }
        else if (item.category === "word_order") { dotColor = "#805ad5"; tagText = t("tag_word_order"); }
        else if (item.level === "low") { dotColor = "#fb8c00"; tagText = t("label_suggestion_prefix"); }
      } else {
        if (item.type === "regional_term") { dotColor = "#3182ce"; tagText = t("filter_regional"); }
        else if (item.type === "protected_term") { dotColor = "#805ad5"; tagText = t("filter_protected"); }
        else if (item.type === "one_to_many") { dotColor = "#805ad5"; tagText = t("filter_multi"); }
        else if (item.type === "multi_to_one") { dotColor = "#f59e0b"; tagText = t("filter_multi"); }
        else if (item.type === "mixed") { dotColor = "#db2777"; tagText = t("filter_mixed"); }
      }

      const tag = document.createElement("div");
      tag.className = "review-card-tag";
      tag.innerHTML = `<span class="dot" style="background:${dotColor};"></span><span>${tagText}</span>`;

      const diff = document.createElement("div");
      diff.className = "review-card-diff";
      diff.textContent = `${item.original} → ${item.suggested || item.original}`;

      card.appendChild(tag);
      card.appendChild(diff);
      if (item.note) {
        const note = document.createElement("div");
        note.className = "review-card-note";
        note.textContent = item.note;
        card.appendChild(note);
      }

      card.addEventListener("click", () => {
        focusItem(item, true);
      });
      list.appendChild(card);
    });
    list.scrollTop = prevListScroll;
  }

  function renderWorkspace() {
    const ws = $("workspace");
    const isFmt = isFormatMode();
    const isConv = isConvertMode();
    const showMainPane = !isConv;
    ws.className = `workspace ${isFmt ? "mode-format" : isConv ? "mode-convert" : "mode-proofread"}`;
    $("paneProofMain").classList.toggle("hidden", !showMainPane);
    $("paneSrc").classList.toggle("hidden", !isConv);
    $("swapDivider").classList.toggle("hidden", !isConv);
    $("paneTgt").classList.toggle("hidden", !isConv);
    const sidePane = ws.querySelector(".pane-side");
    if (sidePane) sidePane.classList.toggle("hidden", isFmt);

    document.querySelectorAll(".mode-switch .mode-btn[data-mode]").forEach((btn) => {
      const m = btn.getAttribute("data-mode");
      const active = (m === "convert" && isConv) || m === state.mode;
      btn.classList.toggle("active", active);
    });

    updateRuleDropdown();
    if (showMainPane) renderProofreadPane();
    if (isConv) {
      renderFilterPills();
      renderConvertPanes();
      renderReviewList();
    } else if (!isFmt) {
      renderFilterPills();
      renderReviewList();
    }
    updateDocMeta();
    updateStatusBar();
    const tabBar = $("docTabBar");
    if (tabBar) tabBar.classList.toggle("hidden", isFmt || isConv);
    const newBlankBtn = $("btnNewBlank");
    if (newBlankBtn) newBlankBtn.classList.toggle("hidden", isFmt || isConv);
    if (!isFmt && !isConv) renderDocTabBar();
  }

  function focusItem(item, centerView) {
    state.activeItemId = item._uid;
    renderWorkspace();
    const container = state.mode === "proofread" ? $("proofRender") : $("tgtRender");
    const targetSpan = container.querySelector(`.mark[data-uid="${CSS.escape(item._uid)}"]`);
    if (targetSpan) {
      targetSpan.scrollIntoView({ behavior: "auto", block: centerView ? "center" : "nearest" });
      openBubble(item, targetSpan);
    }
  }

  function closeBubble() {
    $("floatingBubble").classList.add("hidden");
    state.activeBubbleItem = null;
  }

  function openBubble(item, anchorEl) {
    state.activeItemId = item._uid;
    state.activeBubbleItem = item;
    const bubble = $("floatingBubble");
    bubble.innerHTML = "";

    const title = document.createElement("div");
    title.className = "bubble-title";
    title.textContent =
      item.type === "protected_term"
        ? `${t("label_protected_tag")}：${item.original}`
        : `${item.original} → ${item.suggested}`;
    bubble.appendChild(title);

    if (item.note) {
      const note = document.createElement("div");
      note.className = "bubble-note";
      note.textContent = item.note;
      bubble.appendChild(note);
    }

    // 一简多繁 1/2/3 候选芯片
    if (Array.isArray(item.candidates) && item.candidates.length > 1) {
      const cands = document.createElement("div");
      cands.className = "bubble-cands";
      item.candidates.slice(0, 3).forEach((cand, idx) => {
        const b = document.createElement("button");
        b.className = `btn btn-sm${cand === item.suggested ? " btn-primary" : ""}`;
        b.textContent = `${idx + 1}. ${cand}`;
        b.addEventListener("click", () => applyBubbleChoice(item, cand));
        cands.appendChild(b);
      });
      bubble.appendChild(cands);
    }

    const actions = document.createElement("div");
    actions.className = "bubble-actions";

    const primaryBtn = document.createElement("button");
    primaryBtn.className = "btn btn-primary btn-sm";
    primaryBtn.textContent =
      state.mode === "proofread"
        ? t("btn_bubble_replace", { s: item.suggested })
        : item.type === "protected_term"
        ? t("btn_bubble_keep")
        : t("btn_bubble_accept");
    primaryBtn.addEventListener("click", () => applyBubbleChoice(item, item.suggested));
    actions.appendChild(primaryBtn);

    const ignoreBtn = document.createElement("button");
    ignoreBtn.className = "btn btn-sm";
    ignoreBtn.textContent = t("btn_bubble_ignore");
    ignoreBtn.addEventListener("click", () => {
      const nextItem = findNextItemBeforeRemoval(item._uid);
      if (isConvertMode()) {
        state.convIgnoredIds.add(item._uid);
      } else {
        pushUndo();
        state.ignoredIds.add(item._uid);
      }
      closeBubble();
      renderWorkspace();
      if (nextItem) focusItem(nextItem, false);
    });
    actions.appendChild(ignoreBtn);

    const dictBtn = document.createElement("button");
    dictBtn.className = "btn btn-sm";
    dictBtn.textContent = state.mode === "proofread" ? t("btn_bubble_add_whitelist") : t("btn_bubble_add_dict");
    dictBtn.addEventListener("click", () => addItemToDict(item, bubble));
    actions.appendChild(dictBtn);

    bubble.appendChild(actions);

    const rect = anchorEl.getBoundingClientRect();
    bubble.classList.remove("hidden");
    const top = Math.min(window.innerHeight - bubble.offsetHeight - 16, rect.bottom + 8);
    const left = Math.min(window.innerWidth - bubble.offsetWidth - 16, Math.max(12, rect.left));
    bubble.style.top = `${Math.max(12, top)}px`;
    bubble.style.left = `${left}px`;
  }

  function applyTextChangeInBlock(block, start, end, replacement) {
    const text = String(block.check_text || block.raw_text || "");
    block.check_text = text.slice(0, start) + replacement + text.slice(end);
    if (text === block.raw_text) {
      block.raw_text = block.check_text;
    } else if (Array.isArray(block.offset_map) && start >= 0 && end <= block.offset_map.length && end > start) {
      const rStart = block.offset_map[start];
      const rEnd = block.offset_map[end - 1] + 1;
      block.raw_text = block.raw_text.slice(0, rStart) + replacement + block.raw_text.slice(rEnd);
    }
  }

  function findNextItemBeforeRemoval(targetUid) {
    const items = getFilteredItems();
    const idx = items.findIndex((i) => i._uid === targetUid);
    if (idx < 0 || items.length <= 1) return null;
    if (idx + 1 < items.length) return items[idx + 1];
    return null;
  }

  function suggestWhitelistTerm(item) {
    const orig = String(item.original || "");
    if (orig.length !== 1 || !state.doc) return orig;
    const blk = state.doc.blocks.find((b) => b.block_id === item.block_id);
    if (!blk) return orig;
    const text = String(blk.check_text || blk.raw_text || "");
    const s = Number(item.start ?? 0);
    const e = Number(item.end ?? s + 1);
    const prev = s > 0 ? text[s - 1] : "";
    const next = e < text.length ? text[e] : "";
    // 优先识别叠字词（如「莉莉」），否则取紧邻非标点双字词片段，避免单字（如「的」）误屏蔽全文
    if (prev === orig && s > 0) return text.slice(s - 1, e);
    if (next === orig && e < text.length) return text.slice(s, e + 1);
    const isCjk = (c) => /[\u4e00-\u9fff]/.test(c);
    if (isCjk(prev)) return text.slice(s - 1, e);
    if (isCjk(next)) return text.slice(s, e + 1);
    return orig;
  }

  function applyBubbleChoice(item, chosenText) {
    const nextItem = findNextItemBeforeRemoval(item._uid);
    pushUndo();
    if (state.mode === "proofread" && state.doc) {
      const blk = state.doc.blocks.find((b) => b.block_id === item.block_id);
      if (blk) {
        applyTextChangeInBlock(blk, item.start, item.end, chosenText);
        state.acceptedProofItems.push(Object.assign({}, item, { suggested: chosenText, replacement: chosenText }));
        // 同步后续偏移
        const delta = chosenText.length - (item.end - item.start);
        if (delta !== 0) {
          state.proofIssues.forEach((it) => {
            if (it.block_id === item.block_id && it.start > item.start) {
              it.start += delta;
              it.end += delta;
            }
          });
        }
      }
    } else if (state.convertResult) {
      const tgt = state.convertResult.target_blocks.find((b) => b.block_id === item.block_id);
      if (tgt && chosenText != null) {
        applyTextChangeInBlock(tgt, item.target_start, item.target_end, chosenText);
      }
    }
    if (isConvertMode()) {
      state.convResolvedIds.add(item._uid);
    } else {
      state.resolvedIds.add(item._uid);
      if (state.mode === "proofread") {
        state.proofIssues = state.proofIssues.filter((it, idx) => getItemId(it, idx) !== item._uid);
      }
    }
    closeBubble();
    renderWorkspace();
    if (nextItem) focusItem(nextItem, false);
  }

  async function saveTermToDict(item, bubbleEl, chosenTerm) {
    try {
      const term = String(chosenTerm || item.original || "").trim();
      if (!term) {
        showToast("词条不能为空");
        return;
      }
      let resp;
      if (state.mode === "proofread") {
        resp = await window.LocalAPI.upsertDictItem({
          dict_type: "whitelist",
          term,
          category: "general",
        });
        state.lastAddedDict = { dict_type: "whitelist", id: resp.item.id, term };
        // 顺带隐藏本次文档中被该白名单词条覆盖的同类提示
        state.proofIssues.forEach((it, idx) => {
          const blk = state.doc ? state.doc.blocks.find((b) => b.block_id === it.block_id) : null;
          const ctx = blk ? String(blk.check_text || blk.raw_text || "") : "";
          const uid = getItemId(it, idx);
          if (it.original === term || (ctx && ctx.slice(Math.max(0, it.start - term.length + 1), Math.min(ctx.length, it.end + term.length - 1)).includes(term))) {
            state.ignoredIds.add(uid);
          }
        });
      } else {
        resp = await window.LocalAPI.upsertDictItem({
          dict_type: "protected",
          source_term: term,
          target_term: item.suggested || term,
          direction: state.mode,
          region: "all",
          category: "custom",
        });
        state.lastAddedDict = { dict_type: "protected", id: resp.item.id, term };
      }
      if (isConvertMode()) {
        state.convIgnoredIds.add(item._uid);
      } else {
        state.ignoredIds.add(item._uid);
      }

      // 立即刷新正文划线、右侧清单与底部计数（保留当前滚动位置）
      renderWorkspace();
      showToast(`已加入${state.mode === "proofread" ? "白名单" : "词库"}：「${term}」`, 2600);

      // 保持气泡打开，仅更新底部撤回 / 管理提示
      let footer = bubbleEl.querySelector(".bubble-footer-hint");
      if (!footer) {
        footer = document.createElement("div");
        footer.className = "bubble-footer-hint";
        bubbleEl.appendChild(footer);
      }
      footer.innerHTML = "";
      const txt = document.createElement("span");
      txt.textContent = `${t("hint_added_dict")}：「${term}」`;
      const undoLink = document.createElement("button");
      undoLink.className = "link-btn";
      undoLink.textContent = t("hint_undo_link");
      undoLink.addEventListener("click", async () => {
        if (state.lastAddedDict) {
          try {
            await window.LocalAPI.deleteDictItem(state.lastAddedDict.dict_type, state.lastAddedDict.id);
            state.ignoredIds.delete(item._uid);
            state.lastAddedDict = null;
            closeBubble();
            renderWorkspace();
            showToast("已撤回刚才加入的词条");
          } catch (err) {
            showToast(err.message || t("toast_service_err"));
          }
        }
      });
      const manageLink = document.createElement("button");
      manageLink.className = "link-btn";
      manageLink.textContent = t("hint_manage_link");
      manageLink.addEventListener("click", () => {
        closeBubble();
        openSettings("dict");
      });
      footer.appendChild(txt);
      footer.appendChild(undoLink);
      footer.appendChild(manageLink);
    } catch (err) {
      showToast(err.message || t("toast_service_err"));
    }
  }

  async function addItemToDict(item, bubbleEl) {
    // 简中校对若为单字误报，先弹出气泡内短词确认框（默认预填「莉莉」等上下文词），防止单字误屏蔽全文
    if (state.mode === "proofread" && String(item.original || "").length === 1) {
      const existing = bubbleEl.querySelector(".bubble-wl-editor");
      if (existing) {
        existing.querySelector("input").focus();
        return;
      }
      const box = document.createElement("div");
      box.className = "bubble-wl-editor";
      box.style.cssText = "display:flex;gap:6px;margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);align-items:center;";
      const inp = document.createElement("input");
      inp.className = "input";
      inp.style.cssText = "flex:1;padding:4px 8px;font-size:12px;min-width:90px;";
      inp.value = suggestWhitelistTerm(item);
      inp.placeholder = "建议填完整词组";
      const okBtn = document.createElement("button");
      okBtn.className = "btn btn-primary btn-sm";
      okBtn.textContent = "保存";
      const saveNow = () => saveTermToDict(item, bubbleEl, inp.value);
      okBtn.addEventListener("click", saveNow);
      inp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); saveNow(); }
      });
      box.appendChild(inp);
      box.appendChild(okBtn);
      bubbleEl.appendChild(box);
      inp.focus();
      inp.select();
      return;
    }
    await saveTermToDict(item, bubbleEl, item.original);
  }

  function jumpRelative(step) {
    const items = getFilteredItems();
    if (!items.length) return;
    const idx = items.findIndex((i) => i._uid === state.activeItemId);
    const nextIdx = idx < 0 ? 0 : (idx + step + items.length) % items.length;
    focusItem(items[nextIdx], true);
  }

  async function ensureParsedDoc() {
    if (state.doc && !state.proofModeEditing) return state.doc;
    const raw = $("proofEditor").value || "";
    if (!raw.trim()) return null;
    const parsed = await window.LocalAPI.parseDoc({ raw_content: raw, format: "txt" });
    state.doc = parsed;
    state.sourcePath = null;
    state.ruleChosenForDoc = false;
    return parsed;
  }

  function formatElapsed(sec) {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function formatDurationEstimate(sec) {
    const s = Math.max(1, Math.round(sec));
    if (s < 60) return t("dur_sec", { s });
    const m = Math.floor(s / 60);
    const r = s % 60;
    return r === 0 ? t("dur_min", { m }) : t("dur_min_sec", { m, s: r });
  }

  function estimateDeepProofread(docOrNull, enhMode) {
    let rawText = "";
    if (docOrNull && Array.isArray(docOrNull.blocks)) {
      rawText = docOrNull.blocks
        .filter((b) => !b.skip_check)
        .map((b) => String(b.check_text || b.raw_text || ""))
        .join("\n");
    } else {
      rawText = $("proofEditor").value || "";
    }
    const chars = rawText.replace(/\s/g, "").length;
    if (!chars) return { chars: 0, sentEst: 0, estSec: 0 };
    const sentEst = Math.max(
      1,
      rawText.split(/[。！？；\n]+/).filter((part) => part.trim().length >= 4).length || 1
    );
    const estSec =
      enhMode === "verify"
        ? Math.max(5, Math.min(90, Math.round(chars / 260)))
        : Math.max(5, Math.round(sentEst * 1.1));
    return { chars, sentEst, estSec };
  }

  function showProofProgress(doc, useEnh, enhMode) {
    const modal = $("proofProgressModal");
    if (!modal) return;
    const est = estimateDeepProofread(doc, enhMode);
    const estSec = !useEnh ? Math.max(2, Math.round(est.chars / 1800)) : est.estSec;
    const modelName = getEnhDisplayName();

    $("progressTitle").textContent = !useEnh
      ? t("prog_title_basic")
      : enhMode === "full"
      ? t("prog_title_full")
      : t("prog_title_enh");
    const subEl = $("progressSub");
    if (useEnh && modelName) {
      subEl.textContent = t("prog_model_label", { name: modelName });
      subEl.classList.remove("hidden");
    } else {
      subEl.textContent = "";
      subEl.classList.add("hidden");
    }
    $("progressFill").style.width = "6%";
    $("progressPct").textContent = "6%";
    $("progressElapsed").textContent = t("prog_elapsed", { t: "00:00" });
    const cancelBtn = $("btnCancelProofread");
    if (cancelBtn) {
      cancelBtn.disabled = false;
      cancelBtn.classList.toggle("hidden", !useEnh);
    }

    const startTs = Date.now();
    clearInterval(progressTimer);
    progressTimer = setInterval(() => {
      const elapsed = (Date.now() - startTs) / 1000;
      const pct = Math.min(95, Math.max(6, Math.round((elapsed / estSec) * 95)));
      $("progressFill").style.width = `${pct}%`;
      $("progressPct").textContent = `${pct}%`;
      $("progressElapsed").textContent = t("prog_elapsed", { t: formatElapsed(elapsed) });
    }, 300);

    modal.classList.remove("hidden");
  }

  async function hideProofProgress(completedOk) {
    clearTimeout(progressDelayTimer);
    progressDelayTimer = null;
    clearInterval(progressTimer);
    progressTimer = null;
    const modal = $("proofProgressModal");
    if (!modal || modal.classList.contains("hidden")) return;
    if (completedOk) {
      $("progressFill").style.width = "100%";
      $("progressPct").textContent = "100%";
      await new Promise((r) => setTimeout(r, 150));
    }
    modal.classList.add("hidden");
  }

  function cancelProofread() {
    if (!proofBusy || !activeProofJobId) return;
    proofCancelledByUser = true;
    const cancelBtn = $("btnCancelProofread");
    if (cancelBtn) cancelBtn.disabled = true;
    const jobId = activeProofJobId;
    if (proofAbortCtrl) {
      try { proofAbortCtrl.abort(); } catch (_e) {}
    }
    if (window.LocalAPI && typeof window.LocalAPI.cancelCheckDoc === "function") {
      window.LocalAPI.cancelCheckDoc(jobId).catch(() => {});
    }
  }

  async function runProofread(mode) {
    if (proofBusy) return;
    const isDeep = mode === "deep";
    if (isFormatMode()) {
      state.mode = "proofread";
    }
    if (isDeep) {
      const fetched = await refreshEnhancementUI();
      if (!fetched) {
        showToast(t("toast_service_err"));
        return;
      }
      const st = state.enhStatus || {};
      if (!st.installed || !st.enabled || (!st.runtime_loaded && !st.llama_runtime_found)) {
        const msg = !st.installed
          ? t("deep_no_model_msg")
          : !st.enabled
          ? t("deep_disabled_msg")
          : t("deep_missing_runtime_msg");
        const go = await showConfirmModal({
          title: t("deep_no_model_title"),
          message: msg,
          okText: t("btn_go_settings"),
        });
        if (go) {
          await openSettings("general");
          const enhEl = $("enhBaseModelText");
          if (enhEl && enhEl.scrollIntoView) {
            setTimeout(() => enhEl.scrollIntoView({ behavior: "smooth", block: "center" }), 60);
          }
        }
        return;
      }
    }

    const doc = await ensureParsedDoc();
    if (!doc) return;
    const useEnh = isDeep;
    const enhMode = isDeep ? (state.enhMode === "full" ? "full" : "verify") : "verify";
    proofBusy = true;
    proofCancelledByUser = false;
    activeProofJobId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    proofAbortCtrl = new AbortController();
    const fastBtn = $("btnFastProofread");
    const deepBtn = $("btnDeepProofread");
    if (fastBtn) fastBtn.disabled = true;
    if (deepBtn) deepBtn.disabled = true;
    const activeBtn = isDeep ? deepBtn : fastBtn;
    if (activeBtn) activeBtn.textContent = t("btn_running_proofread");
    if (useEnh) {
      showProofProgress(doc, true, enhMode);
    } else {
      progressDelayTimer = setTimeout(() => { showProofProgress(doc, false, enhMode); }, 250);
    }
    let ok = false;
    try {
      const res = await window.LocalAPI.checkDoc(
        {
          doc_id: doc.doc_id,
          blocks: doc.blocks,
          use_enhancement: useEnh,
          enhancement_mode: enhMode,
          job_id: activeProofJobId,
        },
        proofAbortCtrl.signal
      );
      if (proofCancelledByUser || (res && res.cancelled)) {
        showToast(t("toast_proof_cancelled"));
        return;
      }
      state.proofIssues = res.issues || [];
      state.acceptedProofItems = [];
      state.ignoredIds.clear();
      state.resolvedIds.clear();
      state.proofModeEditing = false;
      ok = true;
      renderWorkspace();
    } catch (err) {
      if (proofCancelledByUser || (err && err.name === "AbortError")) {
        showToast(t("toast_proof_cancelled"));
      } else {
        showToast(err.message || t("toast_service_err"));
      }
    } finally {
      await hideProofProgress(ok);
      proofBusy = false;
      proofAbortCtrl = null;
      activeProofJobId = null;
      proofCancelledByUser = false;
      if (fastBtn) {
        fastBtn.disabled = false;
        fastBtn.textContent = t("btn_fast_proofread");
      }
      if (deepBtn) {
        deepBtn.disabled = false;
        deepBtn.textContent = t("btn_deep_proofread");
      }
    }
  }

  async function ensureConvDoc() {
    if (state.convDoc && !state.convEditing) return state.convDoc;
    const raw = $("convSrcInput").value || "";
    state.convSourceText = raw;
    if (!raw.trim()) {
      state.convDoc = null;
      state.convertResult = null;
      return null;
    }
    const parsed = await window.LocalAPI.parseDoc({ raw_content: raw, format: "txt" });
    state.convDoc = parsed;
    state.convSourcePath = null;
    return parsed;
  }

  async function runConvert() {
    const doc = await ensureConvDoc();
    if (!doc) {
      state.convertResult = null;
      state.mixedItems = [];
      renderWorkspace();
      return;
    }
    const rule = getActiveRule();
    try {
      const res = await window.LocalAPI.convertRun({
        doc_id: doc.doc_id,
        blocks: doc.blocks,
        direction: state.mode,
        rule,
      });
      state.convertResult = res;
      state.mixedItems = [];
      state.convIgnoredIds.clear();
      state.convResolvedIds.clear();
      renderWorkspace();
    } catch (err) {
      showToast(err.message || t("toast_service_err"));
    }
  }

  async function runMixedScan() {
    if (!state.convertResult) return;
    try {
      const res = await window.LocalAPI.checkMixed({
        current_blocks: state.convertResult.target_blocks,
        direction: state.mode,
        rule: getActiveRule(),
      });
      state.mixedItems = res.residual_items || [];
      renderWorkspace();
      showToast(
        state.mixedItems.length
          ? t("toast_mixed_found", { n: state.mixedItems.length })
          : t("toast_mixed_clean")
      );
    } catch (err) {
      showToast(err.message || t("toast_service_err"));
    }
  }

  function applySidePrimary() {
    const items = getFilteredItems();
    if (!items.length) return;
    if (state.mode === "proofread" && state.doc) {
      const highItems = items
        .filter((i) => i.level === "high" && i.auto_applicable !== false)
        .sort((a, b) => b.block_id - a.block_id || b.start - a.start);
      if (!highItems.length) {
        showToast(t("toast_no_high_conf"), 3400);
        return;
      }
      pushUndo();
      highItems.forEach((item) => {
        const blk = state.doc.blocks.find((b) => b.block_id === item.block_id);
        if (blk) {
          applyTextChangeInBlock(blk, item.start, item.end, item.suggested);
          state.acceptedProofItems.push(Object.assign({}, item, { replacement: item.suggested }));
          state.resolvedIds.add(item._uid);
          const delta = item.suggested.length - (item.end - item.start);
          if (delta !== 0) {
            state.proofIssues.forEach((it) => {
              if (it.block_id === item.block_id && it.start > item.start) {
                it.start += delta;
                it.end += delta;
              }
            });
          }
        }
      });
      state.proofIssues = state.proofIssues.filter((it, idx) => !state.resolvedIds.has(getItemId(it, idx)));
    } else if (state.convertResult) {
      items.forEach((item) => state.convResolvedIds.add(item._uid));
    }
    closeBubble();
    renderWorkspace();
  }

  function openRuleModal(initialMode) {
    const startDir = initialMode === "t2s" ? "t2s" : "s2t";
    state.pendingMode = startDir;
    state.pendingModalRule = startDir === "t2s" ? state.currentT2sRule : state.currentS2tRule;
    const cardsEl = $("ruleModalCards");
    cardsEl.innerHTML = "";
    cardsEl.className = "rule-grid-2col";

    const columns = [
      {
        dir: "s2t",
        heading: t("mode_s2t"),
        opts: [
          { id: "s2tw", title: t("rule_s2tw"), desc: t("rule_desc_tw"), ex: t("rule_example_tw") },
          { id: "s2hk", title: t("rule_s2hk"), desc: t("rule_desc_hk"), ex: t("rule_example_hk") },
          { id: "s2t", title: t("rule_s2t"), desc: t("rule_desc_gen"), ex: t("rule_example_gen") },
        ],
      },
      {
        dir: "t2s",
        heading: t("mode_t2s"),
        opts: [
          { id: "tw2s", title: t("rule_tw2s"), desc: t("rule_desc_tw"), ex: t("rule_example_tw") },
          { id: "hk2s", title: t("rule_hk2s"), desc: t("rule_desc_hk"), ex: t("rule_example_hk") },
          { id: "t2s", title: t("rule_t2s"), desc: t("rule_desc_gen"), ex: t("rule_example_gen") },
        ],
      },
    ];

    columns.forEach((col) => {
      const colEl = document.createElement("div");
      const h = document.createElement("div");
      h.className = "rule-col-title";
      h.textContent = col.heading;
      colEl.appendChild(h);
      col.opts.forEach((o) => {
        const card = document.createElement("div");
        card.className = `rule-card${o.id === state.pendingModalRule ? " selected" : ""}`;
        card.innerHTML = `<div class="rule-card-title">${o.title}</div><div class="rule-card-desc">${o.desc}</div><div class="rule-card-ex">${o.ex}</div>`;
        card.addEventListener("click", () => {
          state.pendingMode = col.dir;
          state.pendingModalRule = o.id;
          cardsEl.querySelectorAll(".rule-card").forEach((c) => c.classList.remove("selected"));
          card.classList.add("selected");
        });
        colEl.appendChild(card);
      });
      cardsEl.appendChild(colEl);
    });

    $("chkRememberRule").checked = Boolean(state.settings.remember_convert_rule);
    $("ruleModal").classList.remove("hidden");
  }

  async function switchMode(targetMode) {
    closeBubble();
    state.activeFilter = "all";

    if (targetMode === "proofread") {
      if (state.mode === "proofread") return;
      state.mode = "proofread";
      renderWorkspace();
      return;
    }

    if (targetMode === "format") {
      if (isFormatMode()) return;
      const ctrl = ensureRichController();
      state.mode = "format";
      clearTimeout(richTypingTimer);
      richTypingTimer = null;
      lastRichRawSnapshot = state.richHtml || "";
      if (ctrl) {
        ctrl.setEditorHtml(state.richHtml);
        ctrl.setHtmlSource(state.richHtml);
        ctrl.renderPreview(state.richHtml, "###NextPage###");
      }
      renderWorkspace();
      if (state.fmtView === "visual") $("richEditor").focus();
      return;
    }

    // 合并后的独立「简繁互转」工作区（不带入简中校对文字）
    if (isConvertMode()) return;
    const convDir = state.lastConvertDir || "s2t";
    if (!state.convRuleChosen && !state.settings.remember_convert_rule) {
      openRuleModal(convDir);
      return;
    }
    state.mode = convDir;
    renderWorkspace();
    if (state.convDoc || (state.convSourceText || "").trim()) await runConvert();
  }

  function showBusyModal(title, sub, delayMs) {
    clearTimeout(busyDelayTimer);
    const open = () => {
      $("busyTitle").textContent = title || "";
      const subEl = $("busySub");
      if (sub) {
        subEl.textContent = sub;
        subEl.classList.remove("hidden");
      } else {
        subEl.textContent = "";
        subEl.classList.add("hidden");
      }
      const progWrap = $("busyProgressWrap");
      if (progWrap) progWrap.classList.add("hidden");
      $("busyModal").classList.remove("hidden");
    };
    if (delayMs && delayMs > 0) {
      busyDelayTimer = setTimeout(open, delayMs);
    } else {
      open();
    }
  }

  function updateBusyProgress(pct, leftText) {
    const progWrap = $("busyProgressWrap");
    if (!progWrap) return;
    progWrap.classList.remove("hidden");
    const clamped = Math.max(0, Math.min(100, Number(pct || 0)));
    $("busyProgressFill").style.width = `${clamped}%`;
    $("busyProgressPct").textContent = `${clamped.toFixed(clamped >= 100 ? 0 : 1)}%`;
    $("busyProgressText").textContent = leftText || "";
  }

  function hideBusyModal() {
    clearTimeout(busyDelayTimer);
    busyDelayTimer = null;
    $("busyModal").classList.add("hidden");
  }

  async function runWithBusyModal(title, sub, asyncFn, delayMs) {
    if (busyLocked) return undefined;
    busyLocked = true;
    showBusyModal(title, sub, delayMs || 0);
    try {
      return await asyncFn();
    } finally {
      hideBusyModal();
      busyLocked = false;
    }
  }

  async function handleImport() {
    const nativePath = await window.LocalAPI.openNativeFileDialog();
    if (nativePath) {
      const fName = nativePath.split(/[\\/]/).pop() || nativePath;
      try {
        const doc = await runWithBusyModal(
          t("busy_import_doc"),
          fName,
          () => window.LocalAPI.parseDoc({ file_path: nativePath }),
          180
        );
        if (!doc) return;
        if (isFormatMode()) {
          const rawText = (doc.blocks || []).map((b) => b.raw_text).join("\n");
          const html = window.RichEditor.plainTextToHtml(rawText);
          state.richOriginHtml = html;
          applyRichSnapshot(html);
          return;
        }
        if (isConvertMode()) {
          state.convDoc = doc;
          state.convSourcePath = nativePath;
          state.convSourceText = (doc.blocks || []).map((b) => b.raw_text).join("\n");
          state.convEditing = false;
          $("convSrcInput").value = state.convSourceText;
          await runConvert();
          return;
        }
        loadParsedDocument(doc, nativePath);
      } catch (err) {
        showToast(err.message || t("toast_import_fail"));
      }
      return;
    }
    $("fileInputFallback").value = "";
    $("fileInputFallback").click();
  }

  function loadParsedDocument(doc, path) {
    ensureInitialTab();
    const isBlankEmpty = !state.doc && !($("proofEditor").value || "").trim() && state.proofModeEditing;
    if (!isBlankEmpty) {
      saveActiveTabState();
      const newTab = createEmptyTabData(state.mode);
      state.tabs.push(newTab);
      state.activeTabId = newTab.id;
    }
    state.doc = doc;
    state.sourcePath = path || null;
    state.modified = false;
    state.ruleChosenForDoc = false;
    if (state.mode === "proofread") {
      state.proofIssues = [];
      state.acceptedProofItems = [];
      state.ignoredIds.clear();
      state.resolvedIds.clear();
      state.undoStack = [];
      state.redoStack = [];
      state.proofModeEditing = false;
      $("proofEditor").value = (doc.blocks || []).map((b) => b.raw_text).join("\n");
      renderWorkspace();
    }
  }

  async function handleExport() {
    if (isFormatMode()) {
      const cleanBody = window.RichEditor ? window.RichEditor.sanitizeHtml(getLiveRichHtml()) : "";
      const baseName = "清洗结果.html";
      const nativeSavePath = await window.LocalAPI.saveNativeFileDialog(baseName);
      if (nativeSavePath) {
        try {
          await window.LocalAPI.exportDoc({
            target_path: nativeSavePath,
            format: nativeSavePath.toLowerCase().endsWith(".html") ? "html" : "txt",
            export_mode: "html",
            html_content: cleanBody,
            final_blocks: [{ block_id: 0, raw_text: window.RichEditor.htmlToPlainText(cleanBody) }],
            target_encoding: "utf-8",
            line_ending: "\n",
          });
          showToast(t("toast_export_ok", { path: nativeSavePath }));
        } catch (err) {
          showToast(err.message || t("toast_service_err"));
        }
      }
      return;
    }

    const doc = isConvertMode() ? await ensureConvDoc() : await ensureParsedDoc();
    if (!doc) return;
    const srcPath = isConvertMode() ? state.convSourcePath : state.sourcePath;

    if (
      state.mode === "s2t" &&
      state.settings.warn_gbk_to_hant_utf8 &&
      doc.encoding &&
      !doc.encoding.toLowerCase().startsWith("utf")
    ) {
      showToast(t("toast_gbk_warn"), 4200);
    }

    const suffix = state.mode === "t2s" ? "_简体版" : state.mode === "s2t" ? "_繁体版" : "_校对版";
    const activeTab = state.tabs.find((x) => x.id === state.activeTabId);
    const extMatch = doc.file_name && doc.file_name !== "clipboard.txt" ? doc.file_name.match(/(\.[^.]+)$/) : null;
    const ext = extMatch ? extMatch[1] : ".txt";
    let rawName = doc.file_name && doc.file_name !== "clipboard.txt" ? doc.file_name : (activeTab ? `${getTabDisplayTitle(activeTab, true)}.txt` : "草稿.txt");
    if (activeTab && activeTab.customTitle && activeTab.customTitle.trim()) {
      const cleanCustom = activeTab.customTitle.trim().replace(/[\\/:*?"<>|]/g, "_");
      rawName = cleanCustom.match(/\.[^.]+$/) ? cleanCustom : `${cleanCustom}${ext}`;
    }
    const baseName = rawName.replace(/(\.[^.]+)$/, `${suffix}$1`);
    const nativeSavePath = await window.LocalAPI.saveNativeFileDialog(baseName);

    if (nativeSavePath) {
      try {
        const exportMode =
          doc.format === "docx" && state.mode === "proofread"
            ? "comment"
            : state.mode;
        await runWithBusyModal(
          t("busy_export_doc"),
          baseName,
          () => window.LocalAPI.exportDoc({
            doc_id: doc.doc_id,
            source_path: srcPath,
            target_path: nativeSavePath,
            format: doc.format,
            export_mode: exportMode,
            final_blocks: doc.blocks,
            converted_blocks: state.mode === "proofread" ? null : state.convertResult?.target_blocks,
            accepted_items: state.mode === "proofread" ? state.acceptedProofItems : [],
            target_encoding: state.mode === "s2t" ? "utf-8" : doc.encoding || "utf-8",
            line_ending: doc.line_ending || "\n",
          }),
          180
        );
        state.modified = false;
        updateDocMeta();
        showToast(t("toast_export_ok", { path: nativeSavePath }));
      } catch (err) {
        showToast(err.message || t("toast_service_err"));
      }
      return;
    }

    // 浏览器调试兜底下载
    const outBlocks = state.mode === "proofread" ? doc.blocks : (state.convertResult?.target_blocks || doc.blocks);
    const content = outBlocks.map((b) => b.raw_text).join(doc.line_ending || "\n");
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = baseName;
    a.click();
    URL.revokeObjectURL(url);
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n >= 1024 * 1024 * 1024) return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
    if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    if (n >= 1024) return `${(n / 1024).toFixed(0)} KB`;
    return `${n} B`;
  }

  // ---------- 设置窗口（3 标签） ----------
  async function refreshEnhancementUI() {
    try {
      state.enhStatus = await window.LocalAPI.getEnhancementStatus();
    } catch (_e) {
      return false;
    }
    const st = state.enhStatus || {};
    const dl = st.download || { status: "idle" };
    if (
      (lastEnhDownloadStatus === "downloading" || lastEnhDownloadStatus === "verifying") &&
      dl.status === "done"
    ) {
      showToast(t("enh_toast_dl_done"), 3500);
    }
    lastEnhDownloadStatus = dl.status || "idle";

    if (st.enhancement_mode === "verify" || st.enhancement_mode === "full") {
      state.enhMode = st.enhancement_mode;
      const sel = $("selEnhMode");
      if (sel) sel.value = state.enhMode;
    }

    const baseEl = $("enhBaseModelText");
    if (baseEl) {
      const bm = st.base_model || {};
      const bName = bm.name || bm.id || "macbert4csc-v1";
      const sizeMb = bm.size_bytes ? `（${Math.round(Number(bm.size_bytes) / (1024 * 1024))} MB）` : "";
      baseEl.textContent = `${bName}${sizeMb} · ${t("enh_base_tag")} · ${bm.ready === false ? t("status_model_missing") : t("enh_state_enabled_loaded")}`;
    }

    const listEl = $("enhPackList");
    const catTitleEl = $("enhCatalogTitle");
    const catEl = $("enhCatalogList");
    const emptyEl = $("enhEmptyHint");
    const modeRow = $("enhModeRow");
    const packs = Array.isArray(st.packs) ? st.packs : [];
    const mirrors = Array.isArray(st.mirrors) ? st.mirrors : [];
    const availableCatalog = mirrors.filter((m) => !m.installed);
    const dlBusy = dl.status === "downloading" || dl.status === "verifying";

    if (catTitleEl) catTitleEl.classList.toggle("hidden", availableCatalog.length === 0);
    if (emptyEl) emptyEl.classList.toggle("hidden", packs.length > 0 || availableCatalog.length > 0);
    if (modeRow) modeRow.classList.toggle("hidden", packs.length === 0);

    if (listEl) {
      listEl.innerHTML = "";
      packs.forEach((p) => {
        const row = document.createElement("div");
        row.className = "setting-row";

        const label = document.createElement("span");
        label.className = "enh-status-text";
        const sizeGb = (Number(p.size_bytes || 0) / (1024 * 1024 * 1024)).toFixed(2);
        const stateLabel = p.enabled
          ? (p.runtime_loaded
            ? t("enh_state_enabled_loaded")
            : (st.loading ? t("enh_state_loading") : (st.llama_runtime_found ? t("enh_state_enabled_loaded") : t("enh_state_enabled_no_rt"))))
          : (st.llama_runtime_found ? t("enh_state_ready_off") : t("enh_state_no_rt"));
        label.textContent = `${p.file_name}（${sizeGb} GB）· ${stateLabel}`;
        if (p.enabled && st.load_error && !p.runtime_loaded) {
          label.title = st.load_error;
        }

        const actions = document.createElement("div");
        actions.className = "enh-actions";

        const btnToggle = document.createElement("button");
        btnToggle.type = "button";
        btnToggle.className = "btn btn-sm";
        btnToggle.textContent = p.enabled ? t("enh_btn_disable") : t("enh_btn_enable");
        btnToggle.addEventListener("click", async () => {
          const next = !p.enabled;
          try {
            await runWithBusyModal(
              next ? t("busy_enh_enable") : t("busy_enh_disable"),
              p.file_name,
              async () => {
                await window.LocalAPI.toggleEnhancement(next, p.file_name);
                await refreshEnhancementUI();
              }
            );
            showToast(next ? t("toast_enh_enabled") : t("toast_enh_disabled"));
          } catch (err) {
            showToast(err.message || t("toast_service_err"), 4500);
          }
        });

        const btnRemove = document.createElement("button");
        btnRemove.type = "button";
        btnRemove.className = "btn btn-sm";
        btnRemove.textContent = t("enh_btn_remove");
        btnRemove.addEventListener("click", async () => {
          const ok = await showConfirmModal({
            title: t("enh_remove_title"),
            message: t("enh_confirm_remove", { name: p.file_name }),
            okText: t("enh_btn_remove_confirm"),
          });
          if (!ok) return;
          try {
            await runWithBusyModal(
              t("busy_enh_remove"),
              p.file_name,
              async () => {
                await window.LocalAPI.removeEnhancement(p.file_name);
                await refreshEnhancementUI();
              }
            );
            showToast(t("enh_toast_removed_trash"), 3500);
          } catch (err) {
            showToast(err.message || t("toast_service_err"));
          }
        });

        actions.appendChild(btnToggle);
        actions.appendChild(btnRemove);
        row.appendChild(label);
        row.appendChild(actions);
        listEl.appendChild(row);
      });
    }

    if (catEl) {
      catEl.innerHTML = "";
      availableCatalog.forEach((m) => {
        const item = document.createElement("div");
        item.className = "enh-catalog-item";

        const main = document.createElement("div");
        main.className = "enh-catalog-main";

        const label = document.createElement("span");
        label.className = "enh-status-text";
        const szText = m.size_bytes > 0 ? `（${(Number(m.size_bytes) / (1024 * 1024 * 1024)).toFixed(2)} GB）` : "";
        label.textContent = `${m.name || m.file_name}${szText}`;
        label.title = m.file_name || "";

        const actions = document.createElement("div");
        actions.className = "enh-actions";

        const isThisActive = dlBusy && dl.model_id === m.id;
        if (isThisActive) {
          const btnCancel = document.createElement("button");
          btnCancel.type = "button";
          btnCancel.className = "btn btn-sm";
          btnCancel.textContent = t("enh_btn_cancel_dl");
          btnCancel.addEventListener("click", async () => {
            try {
              await window.LocalAPI.cancelEnhancementDownload();
              showToast(t("enh_toast_dl_cancelled"), 3000);
              await refreshEnhancementUI();
            } catch (err) {
              showToast(err.message || t("toast_service_err"));
            }
          });
          actions.appendChild(btnCancel);
        } else {
          const btnDl = document.createElement("button");
          btnDl.type = "button";
          btnDl.className = "btn btn-sm";
          btnDl.textContent = t("enh_btn_download");
          btnDl.disabled = dlBusy;
          btnDl.addEventListener("click", async () => {
            try {
              await window.LocalAPI.startEnhancementDownload(m.id);
              await refreshEnhancementUI();
            } catch (err) {
              showToast(err.message || t("toast_service_err"), 4500);
            }
          });
          actions.appendChild(btnDl);
        }

        main.appendChild(label);
        main.appendChild(actions);
        item.appendChild(main);

        if (isThisActive) {
          const progWrap = document.createElement("div");
          progWrap.className = "enh-dl-progress";
          const bar = document.createElement("div");
          bar.className = "enh-dl-bar";
          const fill = document.createElement("div");
          fill.className = "enh-dl-bar-fill";
          const pct = Math.max(0, Math.min(100, Number(dl.progress || 0)));
          fill.style.width = `${pct}%`;
          bar.appendChild(fill);

          const meta = document.createElement("div");
          meta.className = "enh-dl-meta";
          if (dl.status === "verifying") {
            meta.textContent = t("enh_dl_verifying");
          } else {
            const doneStr = formatBytes(dl.downloaded_bytes);
            const totStr = dl.total_bytes > 0 ? ` / ${formatBytes(dl.total_bytes)}` : "";
            const spdStr = dl.speed_bps > 0 ? ` · ${formatBytes(dl.speed_bps)}/s` : "";
            meta.textContent = `${pct.toFixed(1)}% · ${doneStr}${totStr}${spdStr}`;
          }
          progWrap.appendChild(bar);
          progWrap.appendChild(meta);
          item.appendChild(progWrap);
        } else if (dl.status === "error" && dl.model_id === m.id && dl.error) {
          const errEl = document.createElement("div");
          errEl.className = "enh-dl-err";
          errEl.textContent = dl.error;
          item.appendChild(errEl);
        }

        catEl.appendChild(item);
      });
    }

    if (enhLoadingPollTimer) {
      clearTimeout(enhLoadingPollTimer);
      enhLoadingPollTimer = null;
    }
    if (dlBusy || st.loading) {
      enhLoadingPollTimer = setTimeout(() => {
        enhLoadingPollTimer = null;
        refreshEnhancementUI();
      }, dlBusy ? 1000 : 2000);
    }

    updateStatusBar();
    return true;
  }

  async function openSettings(tabName) {
    $("settingsModal").classList.remove("hidden");
    switchSettingsTab(tabName || "general");
    refreshEnhancementUI();
  }

  async function switchSettingsTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
    $("tabGeneral").classList.toggle("hidden", tabName !== "general");
    $("tabDict").classList.toggle("hidden", tabName !== "dict");
    $("tabAbout").classList.toggle("hidden", tabName !== "about");
    if (tabName === "dict") {
      await loadAndRenderDicts();
    }
  }

  function syncSettingsControls() {
    $("selUiLang").value = state.settings.ui_language || "zh-CN";
    $("chkPreserveEol").checked = Boolean(state.settings.preserve_line_ending);
    $("chkWarnGbk").checked = Boolean(state.settings.warn_gbk_to_hant_utf8);
    $("chkAskRule").checked = !state.settings.remember_convert_rule;
    updateThemeAndFont();
  }

  async function saveSettingPatch(patch) {
    Object.assign(state.settings, patch);
    updateThemeAndFont();
    try {
      await window.LocalAPI.updateSettings(patch);
    } catch (_e) {
      // 允许无后端时仅内存更新
    }
  }

  async function loadAndRenderDicts() {
    try {
      state.dictCache = await window.LocalAPI.getAllDicts($("dictSearch").value || "");
      renderDictPanel();
    } catch (err) {
      showToast(err.message || t("toast_service_err"));
    }
  }

  function renderDictPanel() {
    const panel = $("dictEditorPanel");
    if (!state.dictCache) return;
    panel.innerHTML = "";
    const sub = state.activeDictSub;

    const addBar = document.createElement("div");
    addBar.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;";
    const inp1 = document.createElement("input");
    inp1.className = "input";
    const inp2 = document.createElement("input");
    inp2.className = "input";
    const addBtn = document.createElement("button");
    addBtn.className = "btn btn-primary btn-sm";
    addBtn.textContent = t("dict_add_btn");

    if (sub === "whitelist") {
      inp1.placeholder = "输入专有名词";
      addBar.appendChild(inp1);
      addBtn.onclick = async () => {
        if (!inp1.value.trim()) return;
        await window.LocalAPI.upsertDictItem({ dict_type: "whitelist", term: inp1.value.trim() });
        inp1.value = "";
        loadAndRenderDicts();
      };
    } else if (sub === "custom_typo") {
      inp1.placeholder = "高频误词";
      inp2.placeholder = "正确写法";
      addBar.appendChild(inp1);
      addBar.appendChild(inp2);
      addBtn.onclick = async () => {
        if (!inp1.value.trim() || !inp2.value.trim()) return;
        await window.LocalAPI.upsertDictItem({ dict_type: "custom_typo", wrong_term: inp1.value.trim(), right_term: inp2.value.trim() });
        inp1.value = "";
        inp2.value = "";
        loadAndRenderDicts();
      };
    } else if (sub === "protected") {
      inp1.placeholder = "原词（如 乾坤）";
      inp2.placeholder = "锁定写法";
      addBar.appendChild(inp1);
      addBar.appendChild(inp2);
      addBtn.onclick = async () => {
        if (!inp1.value.trim()) return;
        await window.LocalAPI.upsertDictItem({
          dict_type: "protected",
          source_term: inp1.value.trim(),
          target_term: inp2.value.trim() || inp1.value.trim(),
          direction: "all",
          region: "all",
        });
        inp1.value = "";
        inp2.value = "";
        loadAndRenderDicts();
      };
    } else {
      inp1.placeholder = "源词（如 软件）";
      inp2.placeholder = "目标词（如 軟體）";
      addBar.appendChild(inp1);
      addBar.appendChild(inp2);
      addBtn.onclick = async () => {
        if (!inp1.value.trim() || !inp2.value.trim()) return;
        await window.LocalAPI.upsertDictItem({
          dict_type: "regional",
          source_term: inp1.value.trim(),
          target_term: inp2.value.trim(),
          direction: "s2t",
          region: "tw",
          action_mode: "suggest",
        });
        inp1.value = "";
        inp2.value = "";
        loadAndRenderDicts();
      };
    }
    addBar.appendChild(addBtn);
    panel.appendChild(addBar);

    const table = document.createElement("table");
    table.className = "dict-table";
    const tbody = document.createElement("tbody");
    const rows =
      sub === "whitelist"
        ? state.dictCache.whitelist_terms
        : sub === "custom_typo"
        ? state.dictCache.custom_typos
        : sub === "protected"
        ? state.dictCache.convert_protected_terms
        : state.dictCache.convert_regional_overrides;

    (rows || []).forEach((r) => {
      const tr = document.createElement("tr");
      const label =
        sub === "whitelist"
          ? r.term
          : sub === "custom_typo"
          ? `${r.wrong_term} → ${r.right_term}`
          : `${r.source_term} → ${r.target_term}`;
      tr.innerHTML = `<td></td><td style="text-align:right;width:80px;"></td>`;
      tr.firstElementChild.textContent = label;
      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-sm";
      delBtn.textContent = t("dict_del_btn");
      delBtn.onclick = async () => {
        try {
          await window.LocalAPI.deleteDictItem(sub, r.id);
          loadAndRenderDicts();
        } catch (err) {
          showToast(err.message || t("toast_service_err"));
        }
      };
      tr.lastElementChild.appendChild(delBtn);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    panel.appendChild(table);
  }

  function bindUppercaseInput(inputEl) {
    if (!inputEl) return;
    const toUpper = () => {
      const val = inputEl.value;
      const upper = val.toUpperCase();
      if (val !== upper) {
        const start = inputEl.selectionStart;
        const end = inputEl.selectionEnd;
        inputEl.value = upper;
        if (start !== null && end !== null && upper.length === val.length) {
          inputEl.setSelectionRange(start, end);
        }
      }
    };
    inputEl.addEventListener("input", (ev) => {
      if (ev.isComposing) return;
      toUpper();
    });
    inputEl.addEventListener("compositionend", toUpper);
  }

  async function handleVerifyActivation(inputEl, msgEl, closeOnboard) {
    const rawUpper = (inputEl.value || "").toUpperCase();
    if (inputEl.value !== rawUpper) inputEl.value = rawUpper;
    const code = rawUpper.trim();
    if (!code) return;
    try {
      const res = await window.LocalAPI.verifyActivation("verify", code);
      if (res.is_activated) {
        msgEl.textContent = "";
        msgEl.classList.add("hidden");
        state.actChecked = true;
        state.activated = true;
        updateActivationUI();
        if (closeOnboard) $("onboardModal").classList.add("hidden");
      } else {
        msgEl.style.color = "#dc2626";
        msgEl.textContent = res.message;
        msgEl.classList.remove("hidden");
      }
    } catch (err) {
      msgEl.style.color = "#dc2626";
      msgEl.textContent = err.message;
      msgEl.classList.remove("hidden");
    }
  }

  async function pollHealthAndInit() {
    // 毫秒级先从外壳拿到本地外观与未激活状态提示，消除首帧字号跳动与「未激活」延迟闪现
    const conn = await window.LocalAPI.initConnection();
    if (conn) {
      if (conn.initialFontSize >= 13 && conn.initialFontSize <= 20) {
        state.settings.font_size = conn.initialFontSize;
      }
      if (conn.initialTheme === "light" || conn.initialTheme === "dark" || conn.initialTheme === "system") {
        state.settings.theme = conn.initialTheme;
      }
      if (conn.initialUiLanguage) {
        state.settings.ui_language = conn.initialUiLanguage;
      }
      if (conn.hasLicenseKey === false) {
        state.actChecked = true;
        state.activated = false;
      }
    }
    // 启动瞬间立即加载本地语言包并应用字号/主题，绝不闪现原始 i18n 键名或 16px→15px 缩放
    await window.I18N.loadLocale(state.settings.ui_language || window.I18N.detectSystemLanguage());
    updateThemeAndFont();
    state.health = "loading";
    renderWorkspace();
    // 窗口刚打开即刻展示首次引导（由外壳毫秒级读取本地配置，不等 Python 解压与模型加载）
    if (conn && conn.shouldShowOnboard) {
      $("onboardModal").classList.remove("hidden");
    }
    // 首帧渲染完成后再显示主窗口，消除 WebView2 首次冷启动白屏闪烁
    requestAnimationFrame(() => window.LocalAPI.showMainWindow());

    // PyInstaller 单文件冷启动解压 + 模型 SHA-256 校验通常需 3-6 秒，留足 20 秒窗口（200ms 轮询更跟手）
    let seenHealth = null;
    for (let i = 0; i < 100; i++) {
      try {
        const h = await window.LocalAPI.health();
        seenHealth = h;
        const ver = h.app_version || "1.1.1";
        $("aboutAppVer").textContent = ver;
        const statusVer = $("statusVersion");
        if (statusVer) statusVer.textContent = `v${ver}`;
        if (h.engine_ready) {
          state.health = "ready";
          break;
        }
      } catch (_e) {
        // 继续等待 Sidecar 启动完成
      }
      await new Promise((r) => setTimeout(r, 200));
    }
    if (state.health !== "ready") {
      state.health = seenHealth && seenHealth.opencc_ready ? "model_missing" : "error";
    }
    updateStatusBar();

    if (onboardUserDismissed) {
      try { await window.LocalAPI.verifyActivation("dismiss", ""); } catch (_e) {}
    }
    const [stRes, actRes] = await Promise.allSettled([
      window.LocalAPI.getSettings(),
      window.LocalAPI.getActivationStatus(),
      refreshEnhancementUI(),
    ]);

    if (stRes.status === "fulfilled" && stRes.value && stRes.value.settings_obj) {
      Object.assign(state.settings, stRes.value.settings_obj);
      state.currentS2tRule = state.settings.default_s2t_rule || "s2hk";
      state.currentT2sRule = state.settings.default_t2s_rule || "hk2s";
      await window.I18N.loadLocale(state.settings.ui_language || window.I18N.detectSystemLanguage());
      syncSettingsControls();
    }

    if (actRes.status === "fulfilled" && actRes.value) {
      const act = actRes.value;
      state.actChecked = true;
      state.activated = Boolean(act.is_activated);
      if (act.blog_url) state.blogUrl = act.blog_url;
      if (act.onboard_blog_url) state.onboardBlogUrl = act.onboard_blog_url;
      if (act.about_blog_url) state.aboutBlogUrl = act.about_blog_url;
      if (act.tutorial_url) state.tutorialUrl = act.tutorial_url;
      if (act.github_url) {
        state.githubUrl = act.github_url;
        const repoBtn = $("aboutRepoLink");
        if (repoBtn) repoBtn.textContent = act.github_url;
        const obRepoBtn = $("onboardRepoLink");
        if (obRepoBtn) obRepoBtn.textContent = act.github_url;
      }
      if (act.should_show_modal && !onboardUserDismissed) {
        $("onboardModal").classList.remove("hidden");
      } else {
        $("onboardModal").classList.add("hidden");
      }
    }
    renderWorkspace();
  }

  function isBlankHtml(raw) {
    if (!raw || !String(raw).trim()) return true;
    return String(raw).replace(/<[^>]+>/g, "").replace(/&nbsp;/gi, "").trim() === "";
  }

  function updateRichHistoryButtons() {
    const uBtn = $("btnRichUndo");
    const rBtn = $("btnRichRestore");
    if (uBtn) uBtn.disabled = !state.richUndoStack || state.richUndoStack.length === 0;
    if (rBtn) {
      const hasOrigin = Boolean(state.richOriginHtml && !isBlankHtml(state.richOriginHtml));
      const sameAsOrigin = hasOrigin && getLiveRichHtml().trim() === state.richOriginHtml.trim();
      rBtn.disabled = !hasOrigin || sameAsOrigin;
    }
  }

  function pushRichUndoSnapshot(snapshotHtml) {
    const val = String(snapshotHtml == null ? "" : snapshotHtml);
    if (state.richUndoStack.length && state.richUndoStack[state.richUndoStack.length - 1] === val) return;
    state.richUndoStack.push(val);
    if (state.richUndoStack.length > 40) state.richUndoStack.shift();
    state.richRedoStack = [];
    updateRichHistoryButtons();
  }

  function ensureRichController() {
    if (richCtrl || !window.RichEditor) return richCtrl;
    richCtrl = window.RichEditor.createController({
      editor: $("richEditor"),
      htmlSource: $("richHtmlSource"),
      preview: $("richPreview"),
      onChange(cleanHtml, rawHtml, isDiscrete, explicitPrevRaw) {
        const currentPrev = explicitPrevRaw != null ? explicitPrevRaw : (lastRichRawSnapshot || state.richHtml || "");
        const nextRaw = rawHtml != null ? rawHtml : cleanHtml;
        if (nextRaw !== currentPrev) {
          if (isDiscrete) {
            clearTimeout(richTypingTimer);
            richTypingTimer = null;
            pushRichUndoSnapshot(currentPrev);
          } else if (!richTypingTimer) {
            pushRichUndoSnapshot(currentPrev);
            richTypingTimer = setTimeout(() => { richTypingTimer = null; }, 350);
          } else {
            clearTimeout(richTypingTimer);
            richTypingTimer = setTimeout(() => { richTypingTimer = null; }, 350);
          }
        }
        state.richHtml = cleanHtml;
        lastRichRawSnapshot = nextRaw;
        // 仅在往空白区粘贴或导入完整内容时记录「复原」基准快照（手打单字不误锁为基准）
        if (isDiscrete && isBlankHtml(currentPrev) && !isBlankHtml(nextRaw)) {
          state.richOriginHtml = nextRaw;
        }
        state.richDirty = true;
        state.modified = true;
        updateDocMeta();
        updateStatusBar();
        updateRichHistoryButtons();
      },
      onNotify(msg) {
        showToast(msg);
      },
    });
    return richCtrl;
  }

  function switchRichView(viewName) {
    const ctrl = ensureRichController();
    if (!ctrl) return;
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    if (state.fmtView === "html") {
      state.richHtml = window.RichEditor.sanitizeHtml($("richHtmlSource").value || "");
    } else if (state.fmtView === "visual") {
      state.richHtml = window.RichEditor.sanitizeHtml($("richEditor").innerHTML || "");
    }
    state.fmtView = viewName;
    if (viewName === "visual") {
      ctrl.setEditorHtml(state.richHtml);
      lastRichRawSnapshot = $("richEditor").innerHTML;
    }
    if (viewName === "html") {
      ctrl.setHtmlSource(state.richHtml);
      lastRichRawSnapshot = $("richHtmlSource").value;
    }
    if (viewName === "preview") {
      ctrl.renderPreview(state.richHtml, "###NextPage###");
      lastRichRawSnapshot = state.richHtml;
    }
    renderProofreadPane();
  }

  function getLiveRichHtml() {
    if (!window.RichEditor) return state.richHtml || "";
    if (state.fmtView === "html") return $("richHtmlSource").value || "";
    if (state.fmtView === "visual") return $("richEditor").innerHTML || "";
    return state.richHtml || "";
  }

  function applyRichSnapshot(html) {
    const ctrl = ensureRichController();
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const rawStr = String(html == null ? "" : html);
    state.richHtml = window.RichEditor ? window.RichEditor.sanitizeHtml(rawStr) : rawStr;
    lastRichRawSnapshot = rawStr;
    state.richDirty = true;
    if (ctrl) {
      ctrl.setEditorHtml(state.richHtml);
      $("richHtmlSource").value = rawStr;
      ctrl.renderPreview(state.richHtml, "###NextPage###");
    }
    updateDocMeta();
    updateStatusBar();
    updateRichHistoryButtons();
  }

  function handleCleanHtml() {
    const ctrl = ensureRichController();
    if (!ctrl || !window.RichEditor) return;
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const rawHtml = getLiveRichHtml();
    if (!state.richOriginHtml && !isBlankHtml(rawHtml)) {
      state.richOriginHtml = rawHtml;
    }
    pushRichUndoSnapshot(rawHtml);
    const indentTwo = Boolean($("chkRichIndentTwo") && $("chkRichIndentTwo").checked);
    const stripLinks = Boolean($("chkStripLinks") ? $("chkStripLinks").checked : true);
    const keepStructure = Boolean($("chkKeepStruct") && $("chkKeepStruct").checked);
    const cleaned = window.RichEditor.cleanHtmlForPublish(rawHtml, {
      indentTwo,
      stripLinks,
      keepStructure,
    });
    state.modified = true;
    applyRichSnapshot(cleaned);
    showToast(t("toast_html_cleaned"));
  }

  function handleRichUndo() {
    if (!state.richUndoStack.length) return;
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const current = getLiveRichHtml();
    state.richRedoStack.push(current);
    applyRichSnapshot(state.richUndoStack.pop());
  }

  function handleRichRedo() {
    if (!state.richRedoStack.length) return;
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const current = getLiveRichHtml();
    state.richUndoStack.push(current);
    applyRichSnapshot(state.richRedoStack.pop());
  }

  function handleRichRestoreOrigin() {
    if (!state.richOriginHtml || isBlankHtml(state.richOriginHtml)) return;
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const current = getLiveRichHtml();
    if (current.trim() !== state.richOriginHtml.trim()) {
      pushRichUndoSnapshot(current);
    }
    applyRichSnapshot(state.richOriginHtml);
    showToast(t("toast_html_restored"));
  }

  function handleRichClearAll() {
    clearTimeout(richTypingTimer);
    richTypingTimer = null;
    const raw = getLiveRichHtml();
    if (raw && raw.trim()) {
      pushRichUndoSnapshot(raw);
    }
    applyRichSnapshot("");
    state.richDirty = false;
    updateRichHistoryButtons();
    if (state.fmtView === "visual") $("richEditor").focus();
    else if (state.fmtView === "html") $("richHtmlSource").focus();
  }

  async function handleCopyFmtContent() {
    const ctrl = ensureRichController();
    if (!ctrl || !window.RichEditor) return;
    const live = getLiveRichHtml();
    state.richHtml = window.RichEditor.sanitizeHtml(live);
    if (state.fmtView === "html") {
      try {
        await navigator.clipboard.writeText(live.trim());
        showToast(t("toast_html_copied"));
      } catch (_e) {
        showToast("复制失败，请全选后按 Ctrl+C");
      }
      return;
    }
    const ok = await ctrl.copyRichText(state.richHtml || "");
    showToast(ok ? t("toast_rich_copied") : "复制失败，请全选后按 Ctrl+C");
  }

  async function handlePasteFromClipboard() {
    if (isFormatMode()) {
      if (state.fmtView === "visual") $("richEditor").focus();
      else if (state.fmtView === "html") $("richHtmlSource").focus();
      showToast("请直接按 Ctrl+V 粘贴（自动保留排版并过滤不安全脚本）");
      return;
    }
    try {
      const text = await navigator.clipboard.readText();
      if (!text || !text.trim()) {
        showToast(t("toast_clipboard_empty"));
        return;
      }
      // 直接粘贴到当前标签页（不再擅自新建空白页）
      pushUndo();
      state.doc = null;
      state.sourcePath = null;
      state.proofIssues = [];
      state.acceptedProofItems = [];
      state.ignoredIds.clear();
      state.resolvedIds.clear();
      state.proofModeEditing = true;
      $("proofEditor").value = text;
      state.modified = true;
      renderWorkspace();
      $("proofEditor").focus();
    } catch (_err) {
      state.proofModeEditing = true;
      renderWorkspace();
      $("proofEditor").focus();
      showToast("请直接在编辑框按 Ctrl+V 粘贴");
    }
  }

  async function handleCopyCurrentText(isConverted) {
    let text = "";
    if (isConverted) {
      const blocks = state.convertResult ? state.convertResult.target_blocks : [];
      text = blocks.map((b) => String(b.raw_text || "")).join("\n");
    } else if (isFormatMode() && window.RichEditor) {
      text = window.RichEditor.htmlToPlainText(state.richHtml || "");
    } else if (state.doc && !state.proofModeEditing) {
      text = (state.doc.blocks || []).map((b) => String(b.raw_text || "")).join(state.doc.line_ending || "\n");
    } else {
      text = $("proofEditor").value || "";
    }
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      showToast(t("toast_copied"));
    } catch (_err) {
      showToast("复制失败，请按 Ctrl+A 后 Ctrl+C");
    }
  }

  const INVISIBLE_BLANK_RE = /[\s\u00a0\u1680\u2000-\u200f\u2028-\u202f\u205f-\u2060\u3000\ufeff\u00ad\ufffc]/g;

  function isEffectivelyBlank(text) {
    return String(text || "").replace(INVISIBLE_BLANK_RE, "") === "";
  }

  function formatLinesForTypeset(rawText, indentTwo) {
    const lines = rawText.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
    const out = [];
    let inFence = false;
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();
      if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
        inFence = !inFence;
        out.push(line.replace(/[ \t\u3000]+$/g, ""));
        continue;
      }
      if (inFence) {
        out.push(line);
        continue;
      }
      // 一键排版：删除所有空行（含零宽空格、不间断空格、Word 隐藏占位符）
      if (isEffectivelyBlank(line)) continue;
      // 保留 Markdown 标题 / 列表 / 引用 / HTML 注释不强行缩进
      const isMdStruct = /^(#{1,6}\s|[-*+]\s|\d+\.\s|>\s?|<!--|---$)/.test(trimmed);
      let cleaned = line.replace(/[ \t\u3000]+$/g, "");
      if (!isMdStruct) {
        // 清理多余段首半角/全角空格并规范中文间连续半角空格
        cleaned = trimmed.replace(/([\u4e00-\u9fff])[ ]{2,}([\u4e00-\u9fff])/g, "$1 $2");
        if (indentTwo) cleaned = "　　" + cleaned;
      }
      out.push(cleaned);
    }
    return out.join("\n");
  }

  async function handleFormatDocument() {
    try {
      const hasDoc = Boolean(state.doc && !state.proofModeEditing);
      if (hasDoc) {
        const blocks = state.doc.blocks || [];
        if (!blocks.length) return;
        pushUndo();
        const prevCount = blocks.length;
        const keptBlocks = [];
        const keptIds = new Set();
        blocks.forEach((blk) => {
          if (blk.type === "code_block" || blk.type === "frontmatter") {
            keptBlocks.push(blk);
            keptIds.add(blk.block_id);
            return;
          }
          if (blk.type === "blank" || isEffectivelyBlank(blk.raw_text)) {
            return;
          }
          // 保留原 block_id 与 format（例如 docx），确保已有校对划线与 Run 级无损导出不失效
          keptBlocks.push(blk);
          keptIds.add(blk.block_id);
        });
        state.doc.blocks = keptBlocks;
        state.proofIssues = state.proofIssues.filter((it) => keptIds.has(it.block_id));
        $("proofEditor").value = keptBlocks.map((b) => String(b.raw_text || "")).join("\n");
        const removed = prevCount - keptBlocks.length;
        renderWorkspace();
        showToast(removed > 0 ? t("toast_formatted_removed", { n: removed }) : t("toast_formatted"));
        return;
      }

      const raw = $("proofEditor").value || "";
      if (!raw.trim()) return;
      pushUndo();
      $("proofEditor").value = formatLinesForTypeset(raw, false);
      state.modified = true;
      updateDocMeta();
      updateStatusBar();
      showToast(t("toast_formatted"));
    } catch (err) {
      showToast(err.message || t("toast_service_err"));
    }
  }

  function bindEvents() {
    document.addEventListener("click", (ev) => {
      if (!ev.target.closest(".rule-dropdown-wrap")) $("ruleMenu").classList.add("hidden");
      if (!ev.target.closest("#tabContextMenu") && !ev.target.closest("#btnTabManage")) closeTabContextMenu();
      if (!ev.target.closest("#floatingBubble") && !ev.target.closest(".mark") && !ev.target.closest(".review-card")) {
        closeBubble();
      }
    });

    $("btnConfirmOk").addEventListener("click", () => resolveConfirmModal(true));
    $("btnConfirmCancel").addEventListener("click", () => resolveConfirmModal(false));

    $("btnTabManage").addEventListener("click", (ev) => {
      ev.stopPropagation();
      const rect = ev.currentTarget.getBoundingClientRect();
      openTabContextMenu(state.activeTabId, rect.right - 160, rect.bottom + 4);
    });
    document.querySelectorAll("#tabContextMenu [data-tab-act]").forEach((btn) => {
      btn.addEventListener("click", () => runTabAction(btn.dataset.tabAct, tabContextTargetId));
    });

    $("btnImport").addEventListener("click", handleImport);
    $("btnNewBlank").addEventListener("click", openNewBlankTab);
    $("btnTabAdd").addEventListener("click", openNewBlankTab);
    $("btnTabScrollLeft").addEventListener("click", () => scrollDocTabList(-260));
    $("btnTabScrollRight").addEventListener("click", () => scrollDocTabList(260));
    $("docTabList").addEventListener("scroll", updateTabScrollButtons);
    window.addEventListener("resize", updateTabScrollButtons);
    $("docTabList").addEventListener("wheel", (ev) => {
      if (Math.abs(ev.deltaY) > Math.abs(ev.deltaX)) {
        ev.currentTarget.scrollLeft += ev.deltaY;
        ev.preventDefault();
        updateTabScrollButtons();
      }
    }, { passive: false });
    $("btnExport").addEventListener("click", handleExport);
    $("btnPaste").addEventListener("click", handlePasteFromClipboard);
    $("btnCopyProof").addEventListener("click", () => handleCopyCurrentText(false));
    $("btnCopyConverted").addEventListener("click", () => handleCopyCurrentText(true));
    $("btnFormat").addEventListener("click", handleFormatDocument);
    $("btnFastProofread").addEventListener("click", () => runProofread("fast"));
    $("btnDeepProofread").addEventListener("click", () => runProofread("deep"));
    $("btnCancelProofread").addEventListener("click", cancelProofread);
    $("btnScanMixed").addEventListener("click", runMixedScan);
    $("btnSidePrimary").addEventListener("click", applySidePrimary);

    // 极简单行 HTML 清洗栏事件
    $("btnRichUndo").addEventListener("click", handleRichUndo);
    $("btnRichRestore").addEventListener("click", handleRichRestoreOrigin);
    $("btnRichClearAll").addEventListener("click", handleRichClearAll);
    document.querySelectorAll(".rich-view-btn").forEach((b) => {
      b.addEventListener("click", () => switchRichView(b.dataset.fmtView));
    });
    $("btnCopyFmt").addEventListener("click", handleCopyFmtContent);
    $("btnCleanHtml").addEventListener("click", handleCleanHtml);

    // 简繁互转独立输入区自动转换
    $("convSrcInput").addEventListener("input", () => {
      state.convSourceText = $("convSrcInput").value || "";
      state.convEditing = true;
      $("srcWordCount").textContent = t("pane_word_count", { n: countChars(null) });
      updateStatusBar();
      clearTimeout(convInputTimer);
      convInputTimer = setTimeout(() => { runConvert(); }, 320);
    });
    $("btnConvEdit").addEventListener("click", () => {
      state.convEditing = true;
      $("convSrcInput").value = state.convSourceText || "";
      renderConvertPanes();
      $("convSrcInput").focus();
    });
    $("btnProofEdit").addEventListener("click", () => {
      if (!state.doc) return;
      const prevScroll = $("proofRender").scrollTop;
      pushUndo();
      const text = (state.doc.blocks || [])
        .map((b) => String(b.raw_text || ""))
        .join(state.doc.line_ending || "\n");
      state.doc = null;
      state.proofModeEditing = true;
      state.proofIssues = [];
      state.acceptedProofItems = [];
      state.ignoredIds.clear();
      state.resolvedIds.clear();
      state.activeItemId = null;
      const editor = $("proofEditor");
      editor.value = text;
      renderWorkspace();
      editor.setSelectionRange(0, 0);
      editor.focus({ preventScroll: true });
      editor.scrollTop = prevScroll;
    });

    ["proofRender", "srcRender", "tgtRender"].forEach((pid) => {
      $(pid).addEventListener("mousedown", () => { state.activePaneId = pid; });
    });

    $("proofEditor").addEventListener("input", () => {
      state.modified = true;
      updateDocMeta();
      updateStatusBar();
    });

    document.querySelectorAll(".mode-switch .mode-btn[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => switchMode(btn.dataset.mode));
    });

    $("ruleTrigger").addEventListener("click", (ev) => {
      ev.stopPropagation();
      $("ruleMenu").classList.toggle("hidden");
    });

    $("btnSwapDir").addEventListener("click", async () => {
      state.mode = state.mode === "t2s" ? "s2t" : "t2s";
      state.lastConvertDir = state.mode;
      state.activeFilter = "all";
      renderWorkspace();
      await runConvert();
    });

    // 双栏同步滚动
    const srcRender = $("srcRender");
    const tgtRender = $("tgtRender");
    function syncScroll(from, to) {
      if (state.isSyncScrolling) return;
      state.isSyncScrolling = true;
      const maxFrom = Math.max(1, from.scrollHeight - from.clientHeight);
      const ratio = from.scrollTop / maxFrom;
      to.scrollTop = ratio * Math.max(0, to.scrollHeight - to.clientHeight);
      requestAnimationFrame(() => { state.isSyncScrolling = false; });
    }
    srcRender.addEventListener("scroll", () => syncScroll(srcRender, tgtRender));
    tgtRender.addEventListener("scroll", () => syncScroll(tgtRender, srcRender));

    // 规则必选弹窗
    $("btnRuleCancel").addEventListener("click", () => $("ruleModal").classList.add("hidden"));
    $("btnRuleConfirm").addEventListener("click", async () => {
      const remember = $("chkRememberRule").checked;
      await saveSettingPatch({ remember_convert_rule: remember });
      if (state.pendingMode === "t2s") {
        state.currentT2sRule = state.pendingModalRule;
        await saveSettingPatch({ default_t2s_rule: state.pendingModalRule });
      } else {
        state.currentS2tRule = state.pendingModalRule;
        await saveSettingPatch({ default_s2t_rule: state.pendingModalRule });
      }
      state.mode = state.pendingMode;
      state.lastConvertDir = state.pendingMode;
      state.convRuleChosen = true;
      $("ruleModal").classList.add("hidden");
      syncSettingsControls();
      renderWorkspace();
      if (state.convDoc || (state.convSourceText || "").trim()) await runConvert();
    });

    // 激活入口（底部状态栏）
    const openAct = () => openSettings("about");
    $("statusUnactivated").addEventListener("click", openAct);
    $("statusHealth").addEventListener("click", () => { if (state.health === "error") pollHealthAndInit(); });

    // 设置窗口
    $("btnSettings").addEventListener("click", () => openSettings("general"));
    $("btnCloseSettings").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
    $("btnDoneSettings").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.addEventListener("click", () => switchSettingsTab(b.dataset.tab));
    });

    $("selUiLang").addEventListener("change", async (ev) => {
      const lang = ev.target.value;
      state.settings.ui_language = lang;
      await window.I18N.loadLocale(lang);
      syncSettingsControls();
      renderWorkspace();
      await saveSettingPatch({ ui_language: lang });
    });

    document.querySelectorAll(".theme-opt").forEach((b) => {
      b.addEventListener("click", () => saveSettingPatch({ theme: b.dataset.themeVal }));
    });
    $("rngFontSize").addEventListener("input", (ev) => {
      saveSettingPatch({ font_size: Number(ev.target.value) });
    });
    $("chkPreserveEol").addEventListener("change", (ev) => saveSettingPatch({ preserve_line_ending: ev.target.checked }));
    $("chkWarnGbk").addEventListener("change", (ev) => saveSettingPatch({ warn_gbk_to_hant_utf8: ev.target.checked }));
    $("chkAskRule").addEventListener("change", (ev) => saveSettingPatch({ remember_convert_rule: !ev.target.checked }));

    // 通用 .gguf 离线增强包导入（列表内逐项绑定启用/停用/移除）
    $("btnEnhOpenDir").addEventListener("click", async () => {
      try {
        await window.LocalAPI.openEnhancementDir();
      } catch (err) {
        showToast(err.message || t("toast_service_err"));
      }
    });
    $("btnEnhImport").addEventListener("click", async () => {
      const path = await window.LocalAPI.pickGgufFileDialog();
      if (!path) return;
      const fName = path.split(/[\\/]/).pop() || path;
      try {
        await runWithBusyModal(
          t("busy_enh_import"),
          fName,
          async () => {
            const startRes = await window.LocalAPI.startEnhancementImport(path);
            let cur = (startRes && startRes.import) || { status: "importing", progress: 0, processed_bytes: 0, total_bytes: 0, speed_bps: 0 };
            const fmtProgress = (st) => {
              const doneGb = (Number(st.processed_bytes || 0) / (1024 ** 3)).toFixed(2);
              const totalGb = (Number(st.total_bytes || 0) / (1024 ** 3)).toFixed(2);
              const speedMb = Number(st.speed_bps || 0) / (1024 ** 2);
              const speedPart = speedMb >= 0.1 ? ` · ${speedMb.toFixed(0)} MB/s` : "";
              return `${doneGb} / ${totalGb} GB${speedPart}`;
            };
            updateBusyProgress(cur.progress, fmtProgress(cur));
            while (cur.status === "importing") {
              await new Promise((resolve) => setTimeout(resolve, 250));
              const poll = await window.LocalAPI.getEnhancementImportStatus();
              cur = (poll && poll.import) || { status: "error", error: t("toast_service_err") };
              if (cur.stage === "hashing") {
                $("busyTitle").textContent = t("enh_dl_verifying");
              } else {
                $("busyTitle").textContent = t("busy_enh_import");
              }
              updateBusyProgress(cur.progress, fmtProgress(cur));
            }
            if (cur.status === "error") {
              throw new Error(cur.error || t("toast_service_err"));
            }
            await refreshEnhancementUI();
          }
        );
        showToast(t("toast_enh_imported"));
      } catch (err) {
        showToast(err.message || t("toast_service_err"), 4500);
      }
    });
    $("selEnhMode").addEventListener("change", async (ev) => {
      const nextMode = ev.target.value;
      state.enhMode = nextMode;
      updateStatusBar();
      try {
        await window.LocalAPI.setEnhancementMode(nextMode);
      } catch (err) {
        showToast(err.message || t("toast_service_err"));
      }
    });

    // 词库标签
    $("dictSearch").addEventListener("input", () => loadAndRenderDicts());
    document.querySelectorAll(".dict-sub-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.activeDictSub = b.dataset.dictSub;
        document.querySelectorAll(".dict-sub-btn").forEach((x) => x.classList.toggle("active", x === b));
        renderDictPanel();
      });
    });
    $("btnDictExport").addEventListener("click", async () => {
      const defaultName = "词库与规则备份.json";
      if (window.__TAURI__) {
        const nativePath = await window.LocalAPI.saveNativeFileDialog(defaultName);
        if (!nativePath) return;
        try {
          await window.LocalAPI.exportDictsToFile(nativePath);
          showToast(t("toast_export_ok", { path: nativePath }));
        } catch (err) {
          showToast(err.message || t("toast_service_err"));
        }
        return;
      }
      const data = await window.LocalAPI.exportDicts();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = defaultName;
      a.click();
      URL.revokeObjectURL(url);
    });
    $("btnDictImport").addEventListener("click", () => $("dictFileInput").click());
    $("dictFileInput").addEventListener("change", async (ev) => {
      const f = ev.target.files[0];
      if (!f) return;
      try {
        await runWithBusyModal(t("busy_dict_import"), f.name, async () => {
          const json = JSON.parse(await f.text());
          await window.LocalAPI.importDicts(json);
          await loadAndRenderDicts();
        });
      } catch (err) {
        showToast(err.message);
      }
    });
    $("btnDictReset").addEventListener("click", async () => {
      const ok = await showConfirmModal({ message: t("dict_reset_confirm") });
      if (!ok) return;
      try {
        await runWithBusyModal(t("busy_dict_reset"), "", async () => {
          await window.LocalAPI.resetDicts();
          await loadAndRenderDicts();
        });
      } catch (err) {
        showToast(err.message || t("toast_service_err"));
      }
    });

    // 关于与更新
    bindUppercaseInput($("aboutActInput"));
    $("aboutActBtn").addEventListener("click", () => handleVerifyActivation($("aboutActInput"), $("aboutActMsg"), false));
    $("aboutBlogBtn").addEventListener("click", () => window.LocalAPI.openExternalUrl(state.aboutBlogUrl || state.blogUrl));
    $("aboutTutorialBtn").addEventListener("click", () => window.LocalAPI.openExternalUrl(state.tutorialUrl));
    $("aboutRepoLink").addEventListener("click", () => window.LocalAPI.openExternalUrl(state.githubUrl));
    let updatePollTimer = null;

    function stopUpdatePolling() {
      if (updatePollTimer) {
        clearInterval(updatePollTimer);
        updatePollTimer = null;
      }
    }

    function formatBytesMb(bytes) {
      return `${(Math.max(0, Number(bytes) || 0) / (1024 * 1024)).toFixed(1)} MB`;
    }

    function renderPatchProgress(st) {
      const wrap = $("updateProgressWrap");
      const txt = $("updateProgressText");
      const fill = $("updateProgressFill");
      const cancelBtn = $("btnCancelUpdate");
      const applyBtn = $("btnApplyUpdate");
      const autoBtn = $("btnAutoUpdate");
      if (!st || st.status === "idle") {
        wrap.classList.add("hidden");
        cancelBtn.classList.add("hidden");
        applyBtn.classList.add("hidden");
        return;
      }
      wrap.classList.remove("hidden");
      const pct = Math.max(0, Math.min(100, Number(st.percent) || 0));
      fill.style.width = `${pct}%`;
      if (st.status === "downloading") {
        autoBtn.disabled = true;
        cancelBtn.classList.remove("hidden");
        applyBtn.classList.add("hidden");
        const sizeHint = st.total_bytes > 0
          ? ` (${formatBytesMb(st.downloaded_bytes)} / ${formatBytesMb(st.total_bytes)})`
          : ` (${formatBytesMb(st.downloaded_bytes)})`;
        txt.textContent = `${t("upd_downloading")} ${pct}%${sizeHint}`;
      } else if (st.status === "verifying") {
        autoBtn.disabled = true;
        cancelBtn.classList.add("hidden");
        applyBtn.classList.add("hidden");
        txt.textContent = t("upd_verifying");
      } else if (st.status === "ready") {
        stopUpdatePolling();
        state.updatePatchPath = st.patch_path || "";
        autoBtn.disabled = false;
        autoBtn.classList.add("hidden");
        cancelBtn.classList.add("hidden");
        applyBtn.classList.remove("hidden");
        txt.textContent = t("upd_ready_tip");
      } else if (st.status === "cancelled") {
        stopUpdatePolling();
        autoBtn.disabled = false;
        cancelBtn.classList.add("hidden");
        applyBtn.classList.add("hidden");
        txt.textContent = t("upd_cancelled");
      } else if (st.status === "error") {
        stopUpdatePolling();
        autoBtn.disabled = false;
        cancelBtn.classList.add("hidden");
        applyBtn.classList.add("hidden");
        txt.textContent = st.error || t("upd_failed");
      }
    }

    function beginUpdatePolling() {
      stopUpdatePolling();
      updatePollTimer = setInterval(async () => {
        try {
          const st = await window.LocalAPI.getPatchStatus();
          renderPatchProgress(st);
        } catch (_err) {
          stopUpdatePolling();
        }
      }, 250);
    }

    $("btnAutoUpdate").addEventListener("click", async () => {
      if (!state.updatePatchInfo) return;
      try {
        const st = await window.LocalAPI.startPatchDownload(
          state.updatePatchInfo.version,
          state.updatePatchInfo.patch_url,
          state.updatePatchInfo.patch_sha256
        );
        renderPatchProgress(st);
        beginUpdatePolling();
      } catch (err) {
        renderPatchProgress({ status: "error", percent: 0, error: err.message });
      }
    });
    $("btnCancelUpdate").addEventListener("click", async () => {
      try {
        const st = await window.LocalAPI.cancelPatchDownload();
        renderPatchProgress(st);
      } catch (_e) {}
    });
    $("btnApplyUpdate").addEventListener("click", async () => {
      if (!state.updatePatchPath) return;
      const ok = await showConfirmModal({ message: t("upd_confirm_apply") });
      if (!ok) return;
      try {
        await window.LocalAPI.applyPatchAndExit(state.updatePatchPath);
      } catch (err) {
        showToast(err.message || t("upd_failed"));
      }
    });
    $("btnDownloadUpdate").addEventListener("click", () => {
      if (state.updateDownloadUrl && state.updateDownloadUrl.startsWith("https://")) {
        window.LocalAPI.openExternalUrl(state.updateDownloadUrl);
      }
    });
    $("btnCheckUpdate").addEventListener("click", async () => {
      stopUpdatePolling();
      $("updateResult").textContent = t("upd_checking");
      $("btnAutoUpdate").classList.add("hidden");
      $("btnAutoUpdate").disabled = false;
      $("btnDownloadUpdate").classList.add("hidden");
      $("updateNotes").classList.add("hidden");
      $("updateNotes").textContent = "";
      $("updateProgressWrap").classList.add("hidden");
      $("btnCancelUpdate").classList.add("hidden");
      $("btnApplyUpdate").classList.add("hidden");
      $("updateProgressFill").style.width = "0%";
      state.updateDownloadUrl = "";
      state.updatePatchInfo = null;
      state.updatePatchPath = "";
      try {
        const res = await window.LocalAPI.checkUpdate();
        $("updateResult").textContent = res.message || "";
        if (res.has_app_update && res.app_info) {
          const dlUrl = String(res.app_info.download_url || "").trim();
          if (dlUrl.startsWith("https://")) {
            state.updateDownloadUrl = dlUrl;
            $("btnDownloadUpdate").classList.remove("hidden");
          }
          const patchUrl = String(res.app_info.patch_url || "").trim();
          const patchSha = String(res.app_info.patch_sha256 || "").trim();
          if (patchUrl && patchSha) {
            state.updatePatchInfo = {
              version: String(res.app_info.version || "").trim(),
              patch_url: patchUrl,
              patch_sha256: patchSha,
            };
            $("btnAutoUpdate").classList.remove("hidden");
          }
          const notes = String(res.app_info.notes || "").trim();
          if (notes) {
            $("updateNotes").textContent = notes;
            $("updateNotes").classList.remove("hidden");
          }
        }
      } catch (err) {
        $("updateResult").textContent = err.message;
      }
    });

    // 首次启动引导弹窗
    bindUppercaseInput($("onboardActInput"));
    $("onboardBlogBtn").addEventListener("click", () => window.LocalAPI.openExternalUrl(state.onboardBlogUrl || state.blogUrl));
    $("onboardActBtn").addEventListener("click", () => handleVerifyActivation($("onboardActInput"), $("onboardActMsg"), true));
    $("onboardSkipBtn").addEventListener("click", async () => {
      onboardUserDismissed = true;
      $("onboardModal").classList.add("hidden");
      try { await window.LocalAPI.verifyActivation("dismiss", ""); } catch (_e) {}
    });
    $("onboardRepoLink").addEventListener("click", () => window.LocalAPI.openExternalUrl(state.githubUrl));

    // 浏览器文件选择兜底
    $("fileInputFallback").addEventListener("change", async (ev) => {
      const f = ev.target.files[0];
      if (!f) return;
      const ext = f.name.toLowerCase().split(".").pop();
      if (!["txt", "md", "markdown"].includes(ext)) {
        showToast(t("toast_import_fail"));
        return;
      }
      const text = await f.text();
      const doc = await window.LocalAPI.parseDoc({ raw_content: text, format: ext });
      doc.file_name = f.name;
      loadParsedDocument(doc, null);
    });

    // 跨平台键盘快捷键（第 6.4 节）
    document.addEventListener("keydown", (ev) => {
      if (busyLocked) {
        ev.preventDefault();
        return;
      }
      if (proofBusy) {
        ev.preventDefault();
        if (ev.key === "Escape" && proofAbortCtrl && !$("btnCancelProofread").classList.contains("hidden")) {
          cancelProofread();
        }
        return;
      }
      const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName) || Boolean(ev.target.isContentEditable);
      const mod = ev.ctrlKey || ev.metaKey;

      if (mod && ev.key.toLowerCase() === "o") { ev.preventDefault(); handleImport(); return; }
      if (mod && ev.key.toLowerCase() === "s") { ev.preventDefault(); handleExport(); return; }
      if (mod && isFormatMode() && (ev.target.id === "richEditor" || ev.target.id === "richHtmlSource")) {
        if (ev.key.toLowerCase() === "z" && !ev.shiftKey) { ev.preventDefault(); handleRichUndo(); return; }
        if (ev.key.toLowerCase() === "y" || (ev.shiftKey && ev.key.toLowerCase() === "z")) { ev.preventDefault(); handleRichRedo(); return; }
      }
      if (mod && !inInput && ev.key.toLowerCase() === "a") { ev.preventDefault(); selectActivePaneText(); return; }
      if (mod && !inInput && ev.key.toLowerCase() === "z" && !ev.shiftKey) { ev.preventDefault(); undo(); return; }
      if (mod && !inInput && (ev.key.toLowerCase() === "y" || (ev.shiftKey && ev.key.toLowerCase() === "z"))) {
        ev.preventDefault(); redo(); return;
      }

      if (ev.key === "Escape") {
        if (!$("confirmModal").classList.contains("hidden")) { resolveConfirmModal(false); return; }
        closeTabContextMenu();
        closeBubble();
        $("ruleModal").classList.add("hidden");
        $("settingsModal").classList.add("hidden");
        return;
      }
      if (ev.altKey && ev.key === "ArrowDown") { ev.preventDefault(); jumpRelative(1); return; }
      if (ev.altKey && ev.key === "ArrowUp") { ev.preventDefault(); jumpRelative(-1); return; }

      if (state.activeBubbleItem && !inInput) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          applyBubbleChoice(state.activeBubbleItem, state.activeBubbleItem.suggested);
        } else if (["1", "2", "3"].includes(ev.key) && Array.isArray(state.activeBubbleItem.candidates)) {
          const cand = state.activeBubbleItem.candidates[Number(ev.key) - 1];
          if (cand) { ev.preventDefault(); applyBubbleChoice(state.activeBubbleItem, cand); }
        } else if (ev.key === "Backspace" || ev.key === "Delete") {
          ev.preventDefault();
          const nextItem = findNextItemBeforeRemoval(state.activeBubbleItem._uid);
          if (isConvertMode()) {
            state.convIgnoredIds.add(state.activeBubbleItem._uid);
          } else {
            pushUndo();
            state.ignoredIds.add(state.activeBubbleItem._uid);
          }
          closeBubble();
          renderWorkspace();
          if (nextItem) focusItem(nextItem, false);
        }
      }
    });
  }

  document.addEventListener("DOMContentLoaded", async () => {
    bindEvents();
    await pollHealthAndInit();
  });
})();
