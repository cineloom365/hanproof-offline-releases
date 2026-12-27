/* 本地 127.0.0.1 回环 API 与 Tauri Shell 桥接封装（绝不访问外部 CDN） */
(function (global) {
  "use strict";

  let baseUrl = "";
  let sessionToken = "";

  async function initConnection() {
    // 优先向 Tauri v2 外壳获取随机高位端口与会话 Token
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        const info = await global.__TAURI__.core.invoke("get_backend_info");
        if (info && info.port) {
          baseUrl = `http://127.0.0.1:${info.port}`;
          sessionToken = info.token || "";
          return {
            baseUrl,
            sessionToken,
            shouldShowOnboard: Boolean(info.should_show_onboard),
            hasLicenseKey: Boolean(info.has_license_key),
            initialFontSize: Number(info.initial_font_size) || 15,
            initialTheme: String(info.initial_theme || "system"),
            initialUiLanguage: String(info.initial_ui_language || ""),
          };
        }
      } catch (_err) {
        // 忽略并走本地参数兜底
      }
    }

    // 浏览器本地调试模式（仅允许 127.0.0.1）
    const params = new URLSearchParams(global.location.search);
    const paramPort = params.get("port");
    const paramToken = params.get("token");
    if (paramPort && /^\d+$/.test(paramPort)) {
      baseUrl = `http://127.0.0.1:${paramPort}`;
    } else if (global.location.hostname === "127.0.0.1" && global.location.port) {
      baseUrl = global.location.origin;
    } else {
      baseUrl = "http://127.0.0.1:18765";
    }
    sessionToken = paramToken || "";
    return { baseUrl, sessionToken };
  }

  function buildHeaders(extra) {
    const headers = Object.assign({ "Content-Type": "application/json" }, extra || {});
    if (sessionToken) headers["X-Local-Token"] = sessionToken;
    return headers;
  }

  async function request(path, options) {
    if (!baseUrl) await initConnection();
    const opts = Object.assign({ method: "GET" }, options || {});
    opts.headers = buildHeaders(opts.headers);
    const resp = await fetch(`${baseUrl}${path}`, opts);
    let data = null;
    try {
      data = await resp.json();
    } catch (_e) {
      data = null;
    }
    if (!resp.ok) {
      const msg = (data && data.detail) ? data.detail : `HTTP ${resp.status}`;
      const err = new Error(msg);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  async function openExternalUrl(url) {
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        await global.__TAURI__.core.invoke("open_external_url", { url });
        return true;
      } catch (_err) {
        // 退回到壳外打开
      }
    }
    if (global.__TAURI__ && global.__TAURI__.shell && typeof global.__TAURI__.shell.open === "function") {
      await global.__TAURI__.shell.open(url);
      return true;
    }
    global.open(url, "_blank", "noopener,noreferrer");
    return true;
  }

  async function openNativeFileDialog() {
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        return await global.__TAURI__.core.invoke("pick_open_file");
      } catch (_e) {
        return null;
      }
    }
    return null;
  }

  async function saveNativeFileDialog(defaultName) {
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        return await global.__TAURI__.core.invoke("pick_save_file", { defaultName });
      } catch (_e) {
        return null;
      }
    }
    return null;
  }

  async function pickGgufFileDialog() {
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        return await global.__TAURI__.core.invoke("pick_gguf_file");
      } catch (_e) {
        return null;
      }
    }
    return null;
  }

  async function setWindowTitle(title) {
    document.title = title;
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        await global.__TAURI__.core.invoke("set_window_title", { title });
      } catch (_e) {
        // 浏览器调试环境忽略
      }
    }
  }

  async function showMainWindow() {
    if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
      try {
        await global.__TAURI__.core.invoke("show_main_window");
      } catch (_e) {
        // 浏览器调试环境忽略
      }
    }
  }

  global.LocalAPI = {
    initConnection,
    health: () => request("/api/v1/health"),
    getActivationStatus: () => request("/api/v1/activation/status"),
    verifyActivation: (action, licenseKey) =>
      request("/api/v1/activation/verify", {
        method: "POST",
        body: JSON.stringify({ action, license_key: licenseKey || "" }),
      }),
    getSettings: () => request("/api/v1/settings"),
    updateSettings: (patch) =>
      request("/api/v1/settings", { method: "PUT", body: JSON.stringify(patch) }),
    parseDoc: (payload) =>
      request("/api/v1/doc/parse", { method: "POST", body: JSON.stringify(payload) }),
    checkDoc: (payload, signal) =>
      request("/api/v1/doc/check", {
        method: "POST",
        body: JSON.stringify(payload),
        signal,
      }),
    cancelCheckDoc: (jobId) =>
      request("/api/v1/doc/check/cancel", {
        method: "POST",
        body: JSON.stringify({ job_id: jobId }),
      }),
    convertRun: (payload) =>
      request("/api/v1/convert/run", { method: "POST", body: JSON.stringify(payload) }),
    checkMixed: (payload) =>
      request("/api/v1/convert/check-mixed", { method: "POST", body: JSON.stringify(payload) }),
    exportDoc: (payload) =>
      request("/api/v1/doc/export", { method: "POST", body: JSON.stringify(payload) }),
    getAllDicts: (search) =>
      request(`/api/v1/dict/all?search=${encodeURIComponent(search || "")}`),
    upsertDictItem: (payload) =>
      request("/api/v1/dict/item", { method: "POST", body: JSON.stringify(payload) }),
    deleteDictItem: (dictType, itemId) =>
      request(`/api/v1/dict/${encodeURIComponent(dictType)}/${itemId}`, { method: "DELETE" }),
    exportDicts: () => request("/api/v1/dict/export"),
    exportDictsToFile: (targetPath) =>
      request("/api/v1/dict/export-file", {
        method: "POST",
        body: JSON.stringify({ target_path: targetPath }),
      }),
    importDicts: (payload) =>
      request("/api/v1/dict/import", { method: "POST", body: JSON.stringify({ payload }) }),
    resetDicts: () => request("/api/v1/dict/reset", { method: "POST" }),
    checkUpdate: () => request("/api/v1/update/check", { method: "POST", body: JSON.stringify({}) }),
    startPatchDownload: (version, patchUrl, patchSha256) =>
      request("/api/v1/update/patch/download", {
        method: "POST",
        body: JSON.stringify({
          version,
          patch_url: patchUrl,
          patch_sha256: patchSha256,
        }),
      }),
    getPatchStatus: () => request("/api/v1/update/patch/status"),
    cancelPatchDownload: () =>
      request("/api/v1/update/patch/cancel", { method: "POST" }),
    applyPatchAndExit: async (patchPath) => {
      if (global.__TAURI__ && global.__TAURI__.core && typeof global.__TAURI__.core.invoke === "function") {
        await global.__TAURI__.core.invoke("apply_patch_and_exit", { patchPath });
        return true;
      }
      throw new Error("当前运行环境不支持直接启动升级包，请点击「前往下载」手动安装");
    },
    getEnhancementStatus: () => request("/api/v1/engine/enhancement/status"),
    openEnhancementDir: () =>
      request("/api/v1/engine/enhancement/open-dir", { method: "POST" }),
    importEnhancement: (packFilePath) =>
      request("/api/v1/engine/enhancement/import", {
        method: "POST",
        body: JSON.stringify({ pack_file_path: packFilePath }),
      }),
    startEnhancementImport: (packFilePath) =>
      request("/api/v1/engine/enhancement/import/start", {
        method: "POST",
        body: JSON.stringify({ pack_file_path: packFilePath }),
      }),
    getEnhancementImportStatus: () =>
      request("/api/v1/engine/enhancement/import/status"),
    toggleEnhancement: (enabled, fileName) =>
      request("/api/v1/engine/enhancement/toggle", {
        method: "POST",
        body: JSON.stringify(fileName ? { enabled: Boolean(enabled), file_name: fileName } : { enabled: Boolean(enabled) }),
      }),
    setEnhancementMode: (enhancementMode) =>
      request("/api/v1/engine/enhancement/mode", {
        method: "POST",
        body: JSON.stringify({ enhancement_mode: enhancementMode }),
      }),
    removeEnhancement: (fileName) =>
      request(
        fileName
          ? `/api/v1/engine/enhancement?file_name=${encodeURIComponent(fileName)}`
          : "/api/v1/engine/enhancement",
        { method: "DELETE" }
      ),
    startEnhancementDownload: (modelId) =>
      request("/api/v1/engine/enhancement/download", {
        method: "POST",
        body: JSON.stringify({ model_id: modelId }),
      }),
    cancelEnhancementDownload: () =>
      request("/api/v1/engine/enhancement/download/cancel", { method: "POST" }),
    openExternalUrl,
    openNativeFileDialog,
    saveNativeFileDialog,
    pickGgufFileDialog,
    setWindowTitle,
    showMainWindow,
  };
})(window);
