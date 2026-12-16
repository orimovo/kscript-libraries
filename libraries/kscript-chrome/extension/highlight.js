(() => {
  const github = location.hostname === "github.com";
  const rows = ".react-file-line, .blob-code-inner, .diff-text-inner, .diff-text, [data-code-text]";
  const candidates = github ? "pre, code, " + rows : "pre, code";
  const colored = ".token, [class^='hljs-'], [class*=' hljs-'], [class^='pl-'], [class*=' pl-'], [style*='color:'], font[color]";
  const label = '[data-lang], [data-language], [lang], [class*="language-"], [class*="lang-"], [class*="highlight-source-"]';
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  let rules;
  const groups = new Map();

  function isKScript(block, text) {
    const marker = block.closest(label);
    if (marker && !marker.matches("html, body")) {
      const language = marker.dataset.lang || marker.dataset.language || marker.lang ||
        marker.className.match(/(?:^|\s)(?:language-|lang-|highlight-source-)([\w+-]+)/i)?.[1];
      if (language) return /^kscript$/i.test(language);
    }
    return block.matches("pre, pre code") &&
      (/^\s*import\s+["']kscript\/[\w-]+["']\s+as\s+\w+/m.test(text) ||
       /\b(?:let|var|echo|export fn)\b/.test(text) && /->\w+\s*\(/.test(text) &&
       /\b(?:echo\s+|\w+\s*:\s*(?:string|int|bool|list|map)\b)/.test(text));
  }

  function theme(element) {
    for (let node = element; node; node = node.parentElement) {
      const rgb = getComputedStyle(node).backgroundColor.match(/^rgb\((\d+), (\d+), (\d+)\)$/);
      if (rgb) return Number(299 * rgb[1] + 587 * rgb[2] + 114 * rgb[3] < 140000);
    }
    const mode = getComputedStyle(element).colorScheme;
    // An ordinary page with a transparent root uses Chrome's white canvas.
    if (mode === "normal") return 0;
    return Number(mode === "dark" || mode !== "light" && scheme.matches);
  }

  function refresh() {
    if (!rules) return;
    for (const name of groups.keys()) CSS.highlights.delete(name);
    groups.clear();
    const files = new Map();
    let remaining = 500000;
    for (const block of document.querySelectorAll(candidates)) {
      if (remaining <= 0) break;
      if (block.isContentEditable || block.closest('[role="textbox"], .cm-editor, .monaco-editor') ||
          block.querySelector("code") || block.querySelector(colored)) continue;
      const text = block.textContent;
      if (!text || text.length > remaining) continue;
      let scan;
      if (github && block.matches(rows)) {
        if (block.querySelector(rows)) continue;
        const file = block.closest("[data-path], [data-file-path], .file, [data-diff-anchor], [data-testid='diff-file']");
        const path = file?.dataset.path || file?.dataset.filePath ||
          file?.querySelector("[data-path]")?.dataset.path ||
          file?.getAttribute("aria-label") ||
          (location.pathname.includes("/blob/") ? location.pathname : "");
        if (!/\.kscript$/i.test(path)) continue;
        const owner = file || document;
        if (!files.has(owner)) files.set(owner, scanner(rules));
        scan = files.get(owner);
      } else {
        if (!isKScript(block, text)) continue;
        scan = scanner(rules);
      }
      remaining -= text.length;
      const palette = theme(block);
      // Walk text nodes once, including tokens split by GitHub's diff markup.
      const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
      let node = walker.nextNode();
      let offset = 0;
      scan(text, (kind, start, end) => {
        const name = "kscript-" + palette + "-" + kind;
        if (!groups.has(name)) groups.set(name, new Highlight());
        while (node && offset < end) {
          const next = offset + node.length;
          if (next > start && node.length) {
            groups.get(name).add(new StaticRange({
              startContainer: node, startOffset: Math.max(0, start - offset),
              endContainer: node, endOffset: Math.min(node.length, end - offset)
            }));
          }
          if (next >= end) break;
          offset = next;
          node = walker.nextNode();
        }
      });
    }
    for (const [name, group] of groups) CSS.highlights.set(name, group);
  }

  let pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    setTimeout(() => { pending = false; refresh(); }, 100);
  }
  const observer = new MutationObserver(records => {
    for (const record of records) {
      const target = record.target;
      if (target === document.documentElement || target.parentElement?.closest(candidates) ||
          target.matches?.(candidates)) return schedule();
      if (record.type === "attributes" && target.querySelector(candidates)) return schedule();
      for (const node of [...record.addedNodes, ...record.removedNodes]) {
        if (node.matches?.(candidates) || node.querySelector?.(candidates)) return schedule();
      }
    }
  });
  observer.observe(document.documentElement, {
    subtree: true, childList: true, characterData: true,
    attributeFilter: ["data-lang", "data-language", "data-path", "data-color-mode", "data-theme", "class"]
  });
  scheme.addEventListener("change", schedule);
  window.navigation?.addEventListener("currententrychange", schedule);
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.rules?.newValue) {
      rules = changes.rules.newValue;
      schedule();
    }
  });
  chrome.storage.local.get("rules").then(async cached => {
    const initial = cached.rules || await chrome.runtime.sendMessage("syntax");
    rules ||= initial;
    refresh();
  });
})();
