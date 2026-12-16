// Run with Playwright and its Chromium installed. All requests use local fixtures.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");

(async () => {
  const dir = path.resolve(process.argv[2] || "extension");
  const context = await chromium.launchPersistentContext("", {
    channel: "chromium", headless: true,
    args: ["--disable-extensions-except=" + dir, "--load-extension=" + dir]
  });
  try {
    const page = await context.newPage();
    page.on("pageerror", error => console.error(error));
    let html;
    await context.route("**/*", route => route.fulfill({ contentType: "text/html", body: html }));
    async function visit(url, fixture) {
      html = fixture;
      await page.goto(url);
    }
    async function check(expected, theme = 0) {
      await page.waitForFunction(([expected, theme]) => {
        const ranges = CSS.highlights.get("kscript-" + theme + "-keyword");
        return ranges && [...ranges].map(r => r.startContainer.data.slice(r.startOffset, r.endOffset)).join(" ") === expected;
      }, [expected, theme], { timeout: 3000 });
    }
    await visit("https://example.test/", `
      <pre><code class="language-kscript">echo "&lt;img&gt;"</code></pre>
      <pre><code class="language-js">let x = 1</code></pre>
      <pre contenteditable class="lang-kscript">var x</pre>
      <pre class="language-kscript"><span class="token keyword">fn</span></pre>
      <pre>import "kscript/html" as html</pre>`);
    await check("echo import as");
    assert.equal(await page.locator("code").first().evaluate(el =>
      getComputedStyle(el, "::highlight(kscript-0-keyword)").color), "rgb(207, 34, 46)");
    assert.equal(await page.locator("code").first().innerHTML(), 'echo "&lt;img&gt;"');
    await page.evaluate(() => document.body.insertAdjacentHTML("beforeend", '<pre data-lang="kscript">return 1</pre>'));
    await check("echo import as return");
    await page.evaluate(() => document.body.lastElementChild.remove());
    await check("echo import as");
    await visit("https://github.com/demo/test", '<div class="highlight-source-kscript"><pre>echo 42</pre></div>');
    await check("echo");
    await visit("https://github.com/demo/test/blob/main/main.kscript", `
      <body style="background:#111"><div class="react-file-line">/*</div>
      <div class="react-file-line">let */ echo "hi"</div></body>`);
    await check("echo", 1);
    await visit("https://github.com/demo/test/pull/1/files", `
      <div class="file"><div data-path="app.kscript"></div><span class="blob-code-inner">export fn test()</span></div>
      <div data-path="app.js"><span class="blob-code-inner">let x</span></div>`);
    await check("export fn");
    await visit("https://github.com/demo/test/commit/abc", `
      <table data-diff-anchor="diff-abc" aria-label="Diff for: src/app.kscript">
        <tr><td><code class="diff-text"><div class="diff-text-inner">return true</div></code></td></tr>
      </table>`);
    await check("return");
    const worker = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker");
    await worker.evaluate(async () => {
      const rules = await (await fetch(chrome.runtime.getURL("syntax.json"))).json();
      rules.keywords.push("sampleKeyword");
      const original = self.fetch;
      try {
        self.fetch = async () => Response.json(rules);
        await update();
        self.fetch = async () => Response.json({ ...rules, keywords: ["invalid.*"] });
        await update();
      } finally {
        self.fetch = original;
      }
    });
    await page.locator(".diff-text-inner").evaluate(el => el.textContent = "sampleKeyword return");
    await check("sampleKeyword return");
    console.log("Chromium extension checks passed");
  } finally {
    await context.close();
  }
})();
