/* 简校·离线版 —— 纯离线零依赖文章格式化编辑引擎（严格白名单 HTML 净化） */
(function (global) {
  "use strict";

  const ALLOWED_TAGS = new Set([
    "P", "BR", "H1", "H2", "H3", "H4", "BLOCKQUOTE", "PRE", "CODE",
    "STRONG", "B", "EM", "I", "U", "S", "DEL", "SUB", "SUP",
    "SPAN", "DIV", "UL", "OL", "LI", "HR", "A",
  ]);
  const VOID_TAGS = new Set(["BR", "HR"]);
  const DROP_TAGS = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "SVG", "MATH", "NOSCRIPT"]);
  const ALLOWED_CSS = new Set([
    "color", "background-color", "font-family", "font-size", "font-weight",
    "font-style", "text-decoration", "text-align", "margin-left", "padding-left",
    "text-indent", "line-height",
  ]);
  const UNSAFE_CSS_RE = /(url\s*\(|expression\s*\(|@import|javascript:|vbscript:|behavior\s*:)/i;
  const ALLOWED_HREF_RE = /^(https?:\/\/|mailto:|#|\/(?!\/)|\.\.?\/)/i;
  const FONT_SIZE_MAP = {
    "1": "12px",
    "2": "13px",
    "3": "15px",
    "4": "16px",
    "5": "18px",
    "6": "24px",
    "7": "28px",
  };
  const BLOCK_TAGS = new Set(["P", "DIV", "H1", "H2", "H3", "H4", "BLOCKQUOTE", "PRE", "LI", "UL", "OL"]);

  function escapeHtml(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeStyle(rawStyle) {
    const kept = [];
    String(rawStyle || "").split(";").forEach((part) => {
      const idx = part.indexOf(":");
      if (idx < 0) return;
      const prop = part.slice(0, idx).trim().toLowerCase();
      const val = part.slice(idx + 1).trim();
      if (ALLOWED_CSS.has(prop) && val && !UNSAFE_CSS_RE.test(val)) {
        kept.push(`${prop}: ${val}`);
      }
    });
    return kept.join("; ");
  }

  function sanitizeNode(node, outDoc) {
    if (node.nodeType === Node.TEXT_NODE) {
      return outDoc.createTextNode(node.nodeValue || "");
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
      return null;
    }

    const rawTag = node.tagName.toUpperCase();
    if (DROP_TAGS.has(rawTag)) return null;

    // 规范化浏览器 execCommand 生成的 legacy <font> 标签为 <span style="...">
    if (rawTag === "FONT") {
      const span = outDoc.createElement("span");
      const styles = [];
      const color = node.getAttribute("color");
      const face = node.getAttribute("face");
      const size = node.getAttribute("size");
      if (color && !UNSAFE_CSS_RE.test(color)) styles.push(`color: ${color}`);
      if (face && !UNSAFE_CSS_RE.test(face)) styles.push(`font-family: ${face}`);
      if (size && FONT_SIZE_MAP[size]) styles.push(`font-size: ${FONT_SIZE_MAP[size]}`);
      const existingStyle = sanitizeStyle(node.getAttribute("style") || "");
      if (existingStyle) styles.push(existingStyle);
      if (styles.length) span.setAttribute("style", styles.join("; "));
      Array.from(node.childNodes).forEach((ch) => {
        const clean = sanitizeNode(ch, outDoc);
        if (clean) span.appendChild(clean);
      });
      return span;
    }

    if (!ALLOWED_TAGS.has(rawTag)) {
      const frag = outDoc.createDocumentFragment();
      Array.from(node.childNodes).forEach((ch) => {
        const clean = sanitizeNode(ch, outDoc);
        if (clean) frag.appendChild(clean);
      });
      return frag;
    }

    const cleanEl = outDoc.createElement(rawTag.toLowerCase());
    const cleanStyle = sanitizeStyle(node.getAttribute("style") || "");
    if (cleanStyle) cleanEl.setAttribute("style", cleanStyle);

    // 保留 <p align="..."> 等常见旧式对齐属性并转为 CSS
    const align = node.getAttribute("align");
    if (align && /^(left|center|right|justify)$/i.test(align) && !/text-align\s*:/i.test(cleanStyle)) {
      const merged = cleanStyle ? `${cleanStyle}; text-align: ${align.toLowerCase()}` : `text-align: ${align.toLowerCase()}`;
      cleanEl.setAttribute("style", merged);
    }

    if (rawTag === "A") {
      const href = (node.getAttribute("href") || "").trim();
      if (ALLOWED_HREF_RE.test(href)) {
        cleanEl.setAttribute("href", href);
        if (/^https?:\/\//i.test(href)) {
          cleanEl.setAttribute("target", "_blank");
          cleanEl.setAttribute("rel", "noopener noreferrer");
        }
      }
    }

    if (!VOID_TAGS.has(rawTag)) {
      Array.from(node.childNodes).forEach((ch) => {
        const clean = sanitizeNode(ch, outDoc);
        if (clean) cleanEl.appendChild(clean);
      });
    }
    return cleanEl;
  }

  function isEmptyHtml(rawHtml) {
    const str = String(rawHtml || "").trim();
    if (!str) return true;
    const parser = new DOMParser();
    const doc = parser.parseFromString(str, "text/html");
    if (doc.body.querySelector("hr")) return false;
    const text = (doc.body.textContent || "").replace(/[\s\u00a0\u200b]/g, "");
    return text.length === 0;
  }

  function sanitizeHtml(dirtyHtml) {
    const parser = new DOMParser();
    const parsed = parser.parseFromString(String(dirtyHtml || ""), "text/html");
    const outDoc = document.implementation.createHTMLDocument("");
    const wrap = outDoc.createElement("div");
    Array.from(parsed.body.childNodes).forEach((ch) => {
      const clean = sanitizeNode(ch, outDoc);
      if (clean) wrap.appendChild(clean);
    });
    const out = wrap.innerHTML;
    return isEmptyHtml(out) ? "" : out;
  }

  function plainTextToHtml(text) {
    const normalized = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const nonEmpty = normalized.split("\n").filter((line) => line.trim() !== "");
    if (!nonEmpty.length) return "";
    return nonEmpty.map((line) => `<p>${escapeHtml(line)}</p>`).join("\n");
  }

  function htmlToPlainText(rawHtml) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(sanitizeHtml(rawHtml), "text/html");
    const lines = [];

    function walkList(listEl, ordered) {
      let idx = 1;
      Array.from(listEl.children).forEach((li) => {
        if (li.tagName.toUpperCase() === "LI") {
          const prefix = ordered ? `${idx++}. ` : "- ";
          lines.push(prefix + (li.textContent || "").replace(/\u00a0/g, " "));
        }
      });
    }

    function walk(parent) {
      let inlineBuf = "";
      function flushInline() {
        if (inlineBuf !== "") {
          lines.push(inlineBuf.replace(/\u00a0/g, " "));
          inlineBuf = "";
        }
      }
      Array.from(parent.childNodes).forEach((node) => {
        if (node.nodeType === Node.TEXT_NODE) {
          inlineBuf += node.nodeValue || "";
          return;
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        const tag = node.tagName.toUpperCase();
        if (tag === "BR") {
          flushInline();
          return;
        }
        if (tag === "HR") {
          flushInline();
          lines.push("---");
          return;
        }
        if (tag === "UL" || tag === "OL") {
          flushInline();
          walkList(node, tag === "OL");
          return;
        }
        if (BLOCK_TAGS.has(tag)) {
          flushInline();
          const hasChildBlocks = Array.from(node.childNodes).some(
            (c) => c.nodeType === Node.ELEMENT_NODE && (BLOCK_TAGS.has(c.tagName.toUpperCase()) || c.tagName.toUpperCase() === "HR")
          );
          if (hasChildBlocks) {
            walk(node);
          } else {
            lines.push((node.textContent || "").replace(/\u00a0/g, " "));
          }
          return;
        }
        inlineBuf += node.textContent || "";
      });
      flushInline();
    }

    walk(doc.body);
    while (lines.length && lines[lines.length - 1] === "") lines.pop();
    return lines.join("\n");
  }

  function formatHtmlPretty(rawHtml) {
    const clean = sanitizeHtml(rawHtml);
    if (!clean) return "";
    return clean
      .replace(/></g, ">\n<")
      .replace(/\n(<\/?(strong|b|em|i|u|s|del|sub|sup|span|code|a)\b)/gi, "$1")
      .replace(/(<\/(strong|b|em|i|u|s|del|sub|sup|span|code|a)>)\n/gi, "$1")
      .replace(/<p>\s*<br\s*\/?>\s*<\/p>/gi, "<p><br /></p>")
      .trim();
  }

  function cleanHtmlForPublish(dirtyHtml, options) {
    // 专用于「HTML 清洗」：剔除网页复制带出的标签壳、样式、属性、链接/网址与空行
    const opts = typeof options === "boolean" ? { indentTwo: options } : (options || {});
    const indentTwo = Boolean(opts.indentTwo);
    const stripLinks = opts.stripLinks !== false;
    const keepStructure = Boolean(opts.keepStructure);

    const parser = new DOMParser();
    const parsed = parser.parseFromString(String(dirtyHtml || ""), "text/html");
    const outDoc = document.implementation.createHTMLDocument("");
    const outWrap = outDoc.createElement("div");

    const SEMANTIC_BLOCKS = new Set(["P", "H1", "H2", "H3", "H4", "BLOCKQUOTE", "PRE", "UL", "OL", "HR"]);
    const KEEP_INLINE = new Set(["STRONG", "B", "EM", "I", "U", "S", "DEL", "SUB", "SUP", "CODE", "A"]);

    function normalizeInlineText(txt) {
      return String(txt || "").replace(/\u00a0/g, " ").replace(/[ \t]{2,}/g, " ");
    }

    const CJK_OR_PUNCT_RE = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
    function stripRedundantSpaces(el) {
      const walker = outDoc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const nodes = [];
      let cur = walker.nextNode();
      while (cur) {
        nodes.push(cur);
        cur = walker.nextNode();
      }
      if (!nodes.length) return;

      // 1) 单节点内：合并连续空白，去除中文与中文/英文/数字/标点之间的空格（保留英文词间空格）
      nodes.forEach((n) => {
        let s = String(n.nodeValue || "").replace(/[\u00a0\t]+/g, " ").replace(/[ ]{2,}/g, " ");
        s = s.replace(
          /([\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])[ ]+(?=[A-Za-z0-9._\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])/g,
          "$1"
        );
        s = s.replace(
          /(?<=[A-Za-z0-9._\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])[ ]+([\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])/g,
          "$1"
        );
        n.nodeValue = s;
      });

      // 2) 跨内联标签边界：清理纯空格节点及与中文相邻的边界空格
      for (let k = 0; k < nodes.length; k++) {
        let s = nodes[k].nodeValue || "";
        if (!s) continue;
        let prevChar = "";
        for (let i = k - 1; i >= 0; i--) {
          if (nodes[i].nodeValue) { prevChar = nodes[i].nodeValue.slice(-1); break; }
        }
        let nextChar = "";
        for (let i = k + 1; i < nodes.length; i++) {
          if (nodes[i].nodeValue) { nextChar = nodes[i].nodeValue[0]; break; }
        }
        if (/^[ ]+$/.test(s)) {
          if (CJK_OR_PUNCT_RE.test(prevChar) || CJK_OR_PUNCT_RE.test(nextChar)) {
            nodes[k].nodeValue = "";
          }
          continue;
        }
        if (/^[ ]+/.test(s)) {
          const afterSpace = s.replace(/^[ ]+/, "")[0] || "";
          if (CJK_OR_PUNCT_RE.test(prevChar) || CJK_OR_PUNCT_RE.test(afterSpace)) {
            s = s.replace(/^[ ]+/, "");
          }
        }
        if (/[ ]+$/.test(s)) {
          const beforeSpace = s.replace(/[ ]+$/, "").slice(-1);
          if (CJK_OR_PUNCT_RE.test(nextChar) || CJK_OR_PUNCT_RE.test(beforeSpace)) {
            s = s.replace(/[ ]+$/, "");
          }
        }
        nodes[k].nodeValue = s;
      }
    }

    function appendCleanInline(srcNode, targetEl) {
      if (srcNode.nodeType === Node.TEXT_NODE) {
        const val = normalizeInlineText(srcNode.nodeValue || "");
        if (val) targetEl.appendChild(outDoc.createTextNode(val));
        return;
      }
      if (srcNode.nodeType !== Node.ELEMENT_NODE) return;
      const tag = srcNode.tagName.toUpperCase();
      if (DROP_TAGS.has(tag)) return;
      if (tag === "BR") {
        targetEl.appendChild(outDoc.createElement("br"));
        return;
      }
      if (tag === "A") {
        if (stripLinks) {
          // 剥离 <a> 标签与 href 地址，保留可读锚文本（如句子中的「BAGEVM」）并清掉纯网址
          Array.from(srcNode.childNodes).forEach((ch) => appendCleanInline(ch, targetEl));
          return;
        }
        const href = (srcNode.getAttribute("href") || "").trim();
        if (ALLOWED_HREF_RE.test(href)) {
          const a = outDoc.createElement("a");
          a.setAttribute("href", href);
          if (/^https?:\/\//i.test(href)) {
            a.setAttribute("target", "_blank");
            a.setAttribute("rel", "noopener noreferrer");
          }
          Array.from(srcNode.childNodes).forEach((ch) => appendCleanInline(ch, a));
          if ((a.textContent || "").trim()) targetEl.appendChild(a);
          return;
        }
        Array.from(srcNode.childNodes).forEach((ch) => appendCleanInline(ch, targetEl));
        return;
      }
      if (keepStructure && KEEP_INLINE.has(tag)) {
        const mapped = tag === "B" ? "strong" : tag === "I" ? "em" : tag.toLowerCase();
        const el = outDoc.createElement(mapped);
        Array.from(srcNode.childNodes).forEach((ch) => appendCleanInline(ch, el));
        if ((el.textContent || "").trim()) targetEl.appendChild(el);
        return;
      }
      // 默认模式下剥离所有 <span>/<font>/<strong>/<em> 等壳，输出纯净文字
      Array.from(srcNode.childNodes).forEach((ch) => appendCleanInline(ch, targetEl));
    }

    function trimEdgeWhitespace(el) {
      while (el.firstChild && el.firstChild.nodeType === Node.TEXT_NODE) {
        const v = (el.firstChild.nodeValue || "").replace(/^[\s\u3000]+/g, "");
        if (v) { el.firstChild.nodeValue = v; break; }
        el.removeChild(el.firstChild);
      }
      while (el.firstChild && el.firstChild.nodeType === Node.ELEMENT_NODE && el.firstChild.tagName === "BR") {
        el.removeChild(el.firstChild);
      }
      while (el.lastChild && el.lastChild.nodeType === Node.TEXT_NODE) {
        const v = (el.lastChild.nodeValue || "").replace(/[\s\u3000]+$/g, "");
        if (v) { el.lastChild.nodeValue = v; break; }
        el.removeChild(el.lastChild);
      }
      while (el.lastChild && el.lastChild.nodeType === Node.ELEMENT_NODE && el.lastChild.tagName === "BR") {
        el.removeChild(el.lastChild);
      }
    }

    function applyIndent(el) {
      if (!indentTwo) return;
      const txt = (el.textContent || "").trim();
      if (!txt || /^(###NextPage###|---$)/.test(txt)) return;
      if (el.firstChild && el.firstChild.nodeType === Node.TEXT_NODE) {
        el.firstChild.nodeValue = "　　" + el.firstChild.nodeValue;
      } else {
        el.insertBefore(outDoc.createTextNode("　　"), el.firstChild);
      }
    }

    function flushParagraph(inlineNodes) {
      if (!inlineNodes.length) return;
      const p = outDoc.createElement("p");
      inlineNodes.forEach((n) => appendCleanInline(n, p));
      inlineNodes.length = 0;
      trimEdgeWhitespace(p);
      stripRedundantSpaces(p);
      if (!(p.textContent || "").trim()) return;
      applyIndent(p);
      outWrap.appendChild(p);
    }

    function walkContainer(parent) {
      const pendingInline = [];
      Array.from(parent.childNodes).forEach((node) => {
        if (node.nodeType === Node.TEXT_NODE) {
          if ((node.nodeValue || "").trim()) pendingInline.push(node);
          return;
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        const tag = node.tagName.toUpperCase();
        if (DROP_TAGS.has(tag)) return;
        if (tag === "BR") {
          flushParagraph(pendingInline);
          return;
        }
        if (tag === "HR") {
          flushParagraph(pendingInline);
          if (keepStructure) outWrap.appendChild(outDoc.createElement("hr"));
          return;
        }
        if (tag === "UL" || tag === "OL") {
          flushParagraph(pendingInline);
          if (keepStructure) {
            const listEl = outDoc.createElement(tag.toLowerCase());
            Array.from(node.children).forEach((ch) => {
              if (ch.tagName.toUpperCase() !== "LI") return;
              const li = outDoc.createElement("li");
              Array.from(ch.childNodes).forEach((c) => appendCleanInline(c, li));
              trimEdgeWhitespace(li);
              stripRedundantSpaces(li);
              if ((li.textContent || "").trim()) listEl.appendChild(li);
            });
            if (listEl.children.length) outWrap.appendChild(listEl);
          } else {
            Array.from(node.children).forEach((ch) => {
              if (ch.tagName.toUpperCase() !== "LI") return;
              const p = outDoc.createElement("p");
              Array.from(ch.childNodes).forEach((c) => appendCleanInline(c, p));
              trimEdgeWhitespace(p);
              stripRedundantSpaces(p);
              if (!(p.textContent || "").trim()) return;
              applyIndent(p);
              outWrap.appendChild(p);
            });
          }
          return;
        }
        if (SEMANTIC_BLOCKS.has(tag)) {
          flushParagraph(pendingInline);
          const hasBlockChild = Array.from(node.children).some(
            (c) => SEMANTIC_BLOCKS.has(c.tagName.toUpperCase()) || c.tagName.toUpperCase() === "DIV"
          );
          if (hasBlockChild) {
            walkContainer(node);
            return;
          }
          const outTag = keepStructure ? tag.toLowerCase() : "p";
          const blk = outDoc.createElement(outTag);
          if (tag === "PRE" && keepStructure) {
            const rawPre = (node.textContent || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trimEnd();
            if (!rawPre.trim()) return;
            blk.textContent = rawPre;
            outWrap.appendChild(blk);
            return;
          }
          Array.from(node.childNodes).forEach((ch) => appendCleanInline(ch, blk));
          trimEdgeWhitespace(blk);
          stripRedundantSpaces(blk);
          if (!(blk.textContent || "").trim()) return;
          if (outTag === "p") applyIndent(blk);
          outWrap.appendChild(blk);
          return;
        }
        if (["DIV", "SECTION", "ARTICLE", "MAIN", "HEADER", "FOOTER", "NAV", "ASIDE", "FIGURE"].includes(tag)) {
          flushParagraph(pendingInline);
          walkContainer(node);
          return;
        }
        pendingInline.push(node);
      });
      flushParagraph(pendingInline);
    }

    walkContainer(parsed.body);
    return Array.from(outWrap.children).map((el) => el.outerHTML).join("\n");
  }

  function buildStandaloneHtml(bodyHtml, title) {
    const safeBody = formatHtmlPretty(bodyHtml);
    const safeTitle = escapeHtml(title || "排版文档");
    return [
      "<!DOCTYPE html>",
      '<html lang="zh-CN">',
      "<head>",
      '  <meta charset="UTF-8" />',
      '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />',
      `  <title>${safeTitle}</title>`,
      "  <style>",
      '    body { max-width: 820px; margin: 32px auto; padding: 0 20px; color: #1f2937; font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif; font-size: 15px; line-height: 1.85; }',
      "    p { margin: 0 0 0.8em; }",
      "    h1, h2, h3, h4 { margin: 1.2em 0 0.6em; line-height: 1.35; }",
      "    blockquote { margin: 0.8em 0; padding: 8px 14px; border-left: 3px solid #2563eb; background: #f8fafc; color: #475569; }",
      "    hr { border: none; border-top: 1px solid #cbd5e1; margin: 1.2em 0; }",
      "    a { color: #2563eb; }",
      "    ul, ol { padding-left: 1.6em; margin: 0.6em 0; }",
      "  </style>",
      "</head>",
      "<body>",
      safeBody,
      "</body>",
      "</html>",
      "",
    ].join("\n");
  }

  function applyTextReplacements(rawHtml, replacements) {
    if (!rawHtml || !Array.isArray(replacements) || !replacements.length) return rawHtml;
    const parser = new DOMParser();
    const doc = parser.parseFromString(sanitizeHtml(rawHtml), "text/html");
    const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    let cur = walker.nextNode();
    while (cur) {
      nodes.push(cur);
      cur = walker.nextNode();
    }
    replacements.forEach((op) => {
      const from = String(op.original || "");
      const to = String(op.replacement != null ? op.replacement : (op.suggested || ""));
      if (!from || from === to) return;
      for (let i = 0; i < nodes.length; i++) {
        const val = nodes[i].nodeValue || "";
        const idx = val.indexOf(from);
        if (idx >= 0) {
          nodes[i].nodeValue = val.slice(0, idx) + to + val.slice(idx + from.length);
          break;
        }
      }
    });
    return doc.body.innerHTML;
  }

  function buildPreviewHtml(rawHtml, pageBreakMarker) {
    const clean = sanitizeHtml(rawHtml);
    const marker = String(pageBreakMarker || "###NextPage###").trim();
    const parser = new DOMParser();
    const doc = parser.parseFromString(clean, "text/html");
    if (marker) {
      Array.from(doc.body.querySelectorAll("p, div")).forEach((el) => {
        if ((el.textContent || "").trim() === marker && el.children.length === 0) {
          const divider = doc.createElement("div");
          divider.className = "rich-page-break";
          divider.textContent = `分页标记：${marker}`;
          el.replaceWith(divider);
        }
      });
    }
    return doc.body.innerHTML || '<p style="color:var(--text-muted);">暂无内容</p>';
  }

  function isValidLinkUrl(raw) {
    return ALLOWED_HREF_RE.test(String(raw || "").trim());
  }

  function createController(opts) {
    const editor = opts.editor;
    const htmlSource = opts.htmlSource;
    const preview = opts.preview;
    const onChange = opts.onChange || (() => {});
    const onNotify = opts.onNotify || (() => {});

    let savedRange = null;

    function saveSelection() {
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0) return;
      const range = sel.getRangeAt(0);
      if (editor.contains(range.commonAncestorContainer)) {
        savedRange = range.cloneRange();
      }
    }

    function restoreSelection() {
      editor.focus();
      if (!savedRange) return false;
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(savedRange);
      return true;
    }

    function ensureStyleMode(useCss) {
      try {
        document.execCommand("styleWithCSS", false, Boolean(useCss));
      } catch (_e) {
        // 忽略旧内核不支持情况
      }
    }

    function exec(cmd, value, useCss) {
      restoreSelection();
      ensureStyleMode(useCss !== false);
      try {
        document.execCommand(cmd, false, value != null ? value : null);
      } catch (_e) {
        // 忽略个别不可执行指令
      }
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
    }

    function applyFontSizePx(px) {
      if (!px) return;
      restoreSelection();
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0) return;
      if (sel.isCollapsed) {
        onNotify("请先选中要调整字号的文字");
        return;
      }
      ensureStyleMode(false);
      document.execCommand("fontSize", false, "7");
      const markerFonts = editor.querySelectorAll('font[size="7"]');
      markerFonts.forEach((f) => {
        const span = document.createElement("span");
        span.style.fontSize = px;
        while (f.firstChild) span.appendChild(f.firstChild);
        f.replaceWith(span);
      });
      ensureStyleMode(true);
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
    }

    function applyBlockFormat(tag) {
      if (!tag) return;
      restoreSelection();
      ensureStyleMode(false);
      document.execCommand("formatBlock", false, `<${tag}>`);
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
    }

    function insertLink(rawUrl) {
      const url = String(rawUrl || "").trim();
      if (!isValidLinkUrl(url)) {
        onNotify("仅支持 http://、https://、mailto: 或站内相对链接");
        return false;
      }
      restoreSelection();
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
        const safeHref = escapeHtml(url);
        const targetAttrs = /^https?:\/\//i.test(url) ? ' target="_blank" rel="noopener noreferrer"' : "";
        document.execCommand("insertHTML", false, `<a href="${safeHref}"${targetAttrs}>${safeHref}</a>`);
      } else {
        document.execCommand("createLink", false, url);
        editor.querySelectorAll("a").forEach((a) => {
          const href = a.getAttribute("href") || "";
          if (/^https?:\/\//i.test(href)) {
            a.setAttribute("target", "_blank");
            a.setAttribute("rel", "noopener noreferrer");
          }
        });
      }
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
      return true;
    }

    function insertPageBreak(marker) {
      const text = String(marker || "###NextPage###").trim();
      if (!text) return;
      restoreSelection();
      document.execCommand("insertHTML", false, `<p>${escapeHtml(text)}</p>`);
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
    }

    function clearFormatting() {
      restoreSelection();
      document.execCommand("removeFormat", false, null);
      document.execCommand("unlink", false, null);
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0) {
        const node = sel.getRangeAt(0).commonAncestorContainer;
        const el = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
        const blk = el && el.closest ? el.closest("h1,h2,h3,h4,blockquote,p,div") : null;
        if (blk && editor.contains(blk)) {
          blk.style.textAlign = "";
          if (/^(H1|H2|H3|H4|BLOCKQUOTE)$/.test(blk.tagName)) {
            document.execCommand("formatBlock", false, "<p>");
          }
        }
      }
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML));
    }

    function handleCleanCopy(ev) {
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;
      const cd = ev.clipboardData || window.clipboardData;
      if (!cd || typeof cd.setData !== "function") return;
      const range = sel.getRangeAt(0);
      const container = document.createElement("div");
      container.appendChild(range.cloneContents());
      const cleanHtml = sanitizeHtml(container.innerHTML);
      const plainText = sel.toString();
      if (!cleanHtml && !plainText) return;
      ev.preventDefault();
      cd.setData("text/html", cleanHtml);
      cd.setData("text/plain", plainText);
    }

    async function copyRichText(rawHtml) {
      const clean = sanitizeHtml(rawHtml);
      const plain = htmlToPlainText(clean);
      try {
        if (navigator.clipboard && typeof window.ClipboardItem === "function") {
          const item = new ClipboardItem({
            "text/html": new Blob([clean], { type: "text/html" }),
            "text/plain": new Blob([plain], { type: "text/plain" }),
          });
          await navigator.clipboard.write([item]);
          return true;
        }
      } catch (_e) {
        // 回退到选区复制
      }
      try {
        const holder = document.createElement("div");
        holder.contentEditable = "true";
        holder.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
        holder.innerHTML = clean;
        const onFallbackCopy = (ev) => {
          const cd = ev.clipboardData || window.clipboardData;
          if (!cd || typeof cd.setData !== "function") return;
          ev.preventDefault();
          cd.setData("text/html", clean);
          cd.setData("text/plain", plain);
        };
        holder.addEventListener("copy", onFallbackCopy);
        document.body.appendChild(holder);
        const range = document.createRange();
        range.selectNodeContents(holder);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        const ok = document.execCommand("copy");
        sel.removeAllRanges();
        holder.removeEventListener("copy", onFallbackCopy);
        holder.remove();
        if (ok) return true;
      } catch (_e) {
        // 忽略
      }
      try {
        await navigator.clipboard.writeText(plain);
        return true;
      } catch (_e) {
        return false;
      }
    }

    editor.addEventListener("mouseup", saveSelection);
    editor.addEventListener("keyup", saveSelection);
    editor.addEventListener("input", (ev) => {
      saveSelection();
      const isDiscrete = Boolean(ev && ev.inputType && ev.inputType.startsWith("insertFromPaste"));
      onChange(sanitizeHtml(editor.innerHTML), editor.innerHTML, isDiscrete);
    });
    editor.addEventListener("paste", (ev) => {
      ev.preventDefault();
      const cd = ev.clipboardData || window.clipboardData;
      if (!cd) return;
      const prevRaw = editor.innerHTML;
      const htmlData = cd.getData("text/html");
      const textData = cd.getData("text/plain");
      if (htmlData && htmlData.trim()) {
        const clean = sanitizeHtml(htmlData);
        document.execCommand("insertHTML", false, clean);
      } else if (textData) {
        const lines = textData.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
        const html = lines.map((l) => escapeHtml(l)).join("<br>");
        document.execCommand("insertHTML", false, html);
      }
      saveSelection();
      onChange(sanitizeHtml(editor.innerHTML), editor.innerHTML, true, prevRaw);
    });

    editor.addEventListener("copy", handleCleanCopy);
    if (preview) preview.addEventListener("copy", handleCleanCopy);

    htmlSource.addEventListener("input", (ev) => {
      const isDiscrete = Boolean(ev && ev.inputType && ev.inputType.startsWith("insertFromPaste"));
      onChange(sanitizeHtml(htmlSource.value), htmlSource.value, isDiscrete);
    });

    return {
      saveSelection,
      restoreSelection,
      exec,
      applyFontSizePx,
      applyBlockFormat,
      insertLink,
      insertPageBreak,
      clearFormatting,
      copyRichText,
      setEditorHtml(rawHtml) {
        editor.innerHTML = sanitizeHtml(rawHtml || "");
      },
      setHtmlSource(rawHtml) {
        htmlSource.value = formatHtmlPretty(rawHtml || "");
      },
      renderPreview(rawHtml, marker) {
        preview.innerHTML = buildPreviewHtml(rawHtml, marker);
      },
    };
  }

  global.RichEditor = {
    sanitizeHtml,
    plainTextToHtml,
    htmlToPlainText,
    formatHtmlPretty,
    cleanHtmlForPublish,
    buildStandaloneHtml,
    applyTextReplacements,
    isValidLinkUrl,
    createController,
  };
})(window);
