/* 纯离线三套静态中文语言包管理器（zh-CN / zh-TW / zh-HK） */
(function (global) {
  "use strict";

  const SUPPORTED = ["zh-CN", "zh-TW", "zh-HK"];
  let currentLang = "zh-CN";
  let dict = {};

  function detectSystemLanguage() {
    const raw = (navigator.language || "zh-CN").toLowerCase();
    if (raw.includes("hk") || raw.includes("mo")) return "zh-HK";
    if (raw.includes("tw") || raw.includes("hant")) return "zh-TW";
    return "zh-CN";
  }

  async function loadLocale(lang) {
    const target = SUPPORTED.includes(lang) ? lang : "zh-CN";
    if (global.LOCALES_BUNDLE && global.LOCALES_BUNDLE[target]) {
      dict = global.LOCALES_BUNDLE[target];
    } else {
      const resp = await fetch(`locales/${target}.json`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`locale load failed: ${target}`);
      dict = await resp.json();
    }
    currentLang = target;
    document.documentElement.setAttribute("lang", target);
    document.title = t("app_title");
    applyDOM();
    return target;
  }

  function t(key, vars) {
    let text = Object.prototype.hasOwnProperty.call(dict, key) ? dict[key] : key;
    if (vars && typeof vars === "object") {
      Object.keys(vars).forEach((k) => {
        text = text.replaceAll(`{${k}}`, String(vars[k]));
      });
    }
    return text;
  }

  function applyDOM() {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (key) el.textContent = t(key);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const key = el.getAttribute("data-i18n-placeholder");
      if (key) el.setAttribute("placeholder", t(key));
    });
    document.querySelectorAll("[data-i18n-title]").forEach((el) => {
      const key = el.getAttribute("data-i18n-title");
      if (key) el.setAttribute("title", t(key));
    });
  }

  function getLang() {
    return currentLang;
  }

  global.I18N = { SUPPORTED, detectSystemLanguage, loadLocale, t, applyDOM, getLang };
})(window);
