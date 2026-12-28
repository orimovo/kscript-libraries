// Exercise the packaged Docs views, providers and commands against the native
// stdio server already running in check.js. No browser or npm dependency.
'use strict';
const assert = require('node:assert/strict');
const { setTimeout: sleep } = require('node:timers/promises');

function secured(html) {
  const nonce = html.match(/script-src 'nonce-([a-zA-Z0-9+/]+)'/)[1];
  assert(nonce.length >= 24);
  assert.match(html, /default-src 'none'/);
  assert(!html.includes('unsafe-inline'));
  assert.equal(html.match(/<script\b/g).length, 1);
  assert(html.includes(`<script nonce="${nonce}">`));
  assert.equal(html.match(/acquireVsCodeApi\(\)/g).length, 1);
  assert(!html.includes('innerHTML'));
  assert(!html.includes('kscript-code'));
  return nonce;
}

function webview() {
  return {
    messages: [],
    postMessage(m) { this.messages.push(m); },
    onDidReceiveMessage(fn) { this.send = fn; },
  };
}

module.exports = async function idepages({ api, registered, doc, at, change, token }) {
  const { Position, Range, window, workspace } = api;
  const editor = window.activeTextEditor;
  const opened = [];
  const executed = [];
  let page, panels = 0;
  api.ViewColumn = { Active: -1 };
  api.TextEditorSelectionChangeKind = { Mouse: 2, Keyboard: 1, Command: 3 };
  api.TextEditorRevealType = { InCenterIfOutsideViewport: 2 };
  api.Selection = class { constructor(anchor, active) { Object.assign(this, { active, anchor, isEmpty: true }); } };
  Position.prototype.translate = function (row, col) { return new Position(this.line + row, this.character + col); };
  Range.prototype.contains = function (p) {
    return p.line === this.start.line && p.character >= this.start.character && p.character <= this.end.character;
  };
  Object.defineProperty(doc, 'lineCount', { get() { return this.text.split('\n').length; } });
  doc.lineAt = i => ({ text: doc.text.split('\n')[i] });
  doc.getWordRangeAtPosition = (p, regex) => {
    for (const m of doc.lineAt(p.line).text.matchAll(new RegExp(regex, 'g'))) {
      if (p.character >= m.index && p.character <= m.index + m[0].length) {
        return new Range(new Position(p.line, m.index), new Position(p.line, m.index + m[0].length));
      }
    }
  };
  editor.revealRange = range => { editor.lastReveal = range; };
  workspace.openTextDocument = async options => {
    assert.deepEqual(Object.keys(options).sort(), ['content', 'language']);
    return options;
  };
  window.showTextDocument = async target => { opened.push(target); return editor; };
  window.createWebviewPanel = (id, title, column, options) => {
    assert.equal(id, 'kscript.docsPage');
    assert.equal(column, api.ViewColumn.Active);
    assert.equal(options.enableScripts, true);
    assert.deepEqual(options.localResourceRoots, []);
    ++panels;
    page = { webview: webview(), reveal() {}, onDidDispose(fn) { this.dispose = fn; } };
    return page;
  };
  window.showInformationMessage = text => { assert.match(text, /no matching entry/); };
  api.commands.executeCommand = async name => { executed.push(name); };

  const view = { visible: true, webview: webview(),
    onDidDispose(fn) { this.dispose = fn; }, onDidChangeVisibility(fn) { this.visibility = fn; } };
  const pane = view.webview;
  const state = registered['kscript.docs.paneState'];
  const select = (p, kind = 3) => {
    editor.selection = new api.Selection(p, p);
    return registered.selection({ textEditor: editor, selections: [editor.selection], kind });
  };
  const follow = async p => {
    editor.selection = new api.Selection(p, p);
    await pane.send({ type: 'follow' });
  };

  editor.selection = new api.Selection(at, at);
  await registered.view.resolveWebviewView(view);
  assert.deepEqual(pane.options, { enableScripts: true, localResourceRoots: [] });
  const nonce = secured(pane.html);
  assert.match(pane.html, /Following the caret · line 7/);
  assert.match(pane.html, /Doubles a count\./);
  assert.match(pane.html, /Defined in file with spaces.kscript, line 3/);
  assert.match(pane.html, /return value \* 2/);
  assert.match(pane.html, /Go to definition/);
  assert.match(pane.html, /ks-tip/);
  assert.match(state().key, /^own:.*:2$/);
  await pane.send({ type: 'goto', location: { uri: 'file:///unrelated.kscript' } });
  assert.equal(opened[0], doc);
  assert.deepEqual(editor.lastReveal.start, new Position(2, 3));

  const local = new api.CompletionItem('ok');
  local.detail = 'let ok: int';
  assert.equal(registered.completion.resolveCompletionItem(local), local);
  assert.notEqual(nonce, secured(pane.html));
  assert.match(pane.html, /Integer/);
  assert.match(pane.html, /let count: int = 1/);
  assert.match(pane.html, /Quick reference/);
  const sample = new api.CompletionItem('test');
  sample.detail = 'test()';
  sample.documentation = '<b>untrusted & text</b></textarea><script>evil()</script>';
  registered.completion.resolveCompletionItem(sample);
  assert.match(pane.html, /&lt;b&gt;untrusted &amp; text&lt;\/b&gt;/);
  secured(pane.html);
  registered['kscript.pinDocs']();
  assert.equal(view.description, 'Pinned');
  assert.match(pane.html, /id="follow"/);
  const pinned = pane.html;
  registered.completion.resolveCompletionItem(local);
  assert.equal(pinned, pane.html);

  change('let ok: int = 1\nlet mail: email = "a@Example.COM"\necho mail.domain\necho ok\necho "echo" // echo');
  await follow(new Position(3, 6));
  assert.match(pane.html, /<code>let ok: int<\/code>/);
  assert.match(pane.html, /<h2>Integer<\/h2>/);
  assert.match(pane.html, /<textarea [^>]+>let count: int = 1<\/textarea>/);
  assert.match(pane.html, /data-related="int"/);
  await pane.send({ type: 'related', name: 'int' });
  assert.equal(state().status, 'Pinned');
  assert.match(pane.html, /data-open="int"/);
  await follow(new Position(2, 1));
  assert.equal(state().key, 'builtin:echo');
  const member = new Position(2, 12);
  await follow(member);
  assert.equal(state().key, 'builtin:email.domain');
  assert.match(pane.html, /email\.domain: string/);
  assert.match(pane.html, /echo contact\.domain/);
  await follow(new Position(4, 7));
  assert.equal(state().key, 'builtin:email.domain', 'quoted keyword keeps the previous page');
  await follow(new Position(4, 17));
  assert.equal(state().key, 'builtin:email.domain', 'comment keeps the previous page');
  assert.equal(await registered.definition.provideDefinition(doc, new Position(4, 7), token), undefined);
  const [link] = await registered.definition.provideDefinition(doc, member, token);
  assert.equal(doc.getText(link.originSelectionRange), 'domain');
  assert.deepEqual(link.targetRange.start, new Position(3, 0));
  assert.equal(link.targetUri, doc.uri);
  await select(link.targetRange.start, api.TextEditorSelectionChangeKind.Mouse);
  assert(!executed.includes('editor.action.showHover'));
  await registered.definition.provideDefinition(doc, member, token);
  await select(link.targetRange.start);
  assert.equal(executed.at(-1), 'editor.action.showHover');
  assert.deepEqual(editor.selection.active, link.originSelectionRange.start);
  const hover = await registered.hover.provideHover(doc, member, token);
  assert.match(hover.contents.value, /command:kscript\.docs\.open\?/);
  assert.match(hover.contents.value, /```kscript\nemail\.domain: string/);
  assert.deepEqual(hover.contents.isTrusted, { enabledCommands: ['kscript.docs.open'] });
  await select(new Position(3, 6));
  assert.doesNotMatch((await registered.hover.provideHover(doc, member, token)).contents.value, /Open full page/);

  await registered['kscript.docs.search']();
  assert.equal(executed.at(-1), 'kscript.docsPane.focus');
  assert.equal(pane.messages.at(-1).type, 'focus');
  const earlier = pane.send({ type: 'search', query: 'money' });
  const latest = pane.send({ type: 'search', query: 'email' });
  await Promise.all([earlier, latest]);
  assert(!pane.messages.some(m => m.query === 'money'), 'ignore superseded searches');
  const { groups } = pane.messages.at(-1);
  assert.deepEqual(groups.map(g => g.title), ['Reference', 'Guides']);
  assert(groups[0].items.some(item => item.name === 'email.domain'));
  assert(groups[1].items.some(item => item.name === '/guide/email'));
  await pane.send({ type: 'open', name: 'email' });
  assert.equal(page.title, 'email · KScript Docs');
  assert.match(page.webview.html, /data-related="email\.domain"/);
  secured(page.webview.html);
  await page.webview.send({ type: 'related', name: 'email.domain' });
  assert.equal(page.title, 'email.domain · KScript Docs');
  await registered['kscript.docs.open']('/guide/for');
  assert.match(page.webview.html, /for item in \[1, 2, 3\]/);
  assert.equal(panels, 1);
  // Run: only on the click's message, with no rights, and only as text.
  assert.match(page.webview.html, /id="run"[^>]*>Run</);
  const run = async code => {
    const before = page.webview.messages.length;
    await page.webview.send({ type: 'run', code });
    return page.webview.messages.slice(before);
  };
  assert.deepEqual(await run('echo "<b>ran</b>"'), [{ type: 'ran', code: 'echo "<b>ran</b>"', text: '<b>ran</b>' }]);
  assert.match((await run('import "kscript/io" as io\necho io.readText("/etc/hostname")'))[0].text, /^KS_GRANT/);
  assert.match((await run('é'.repeat(32769)))[0].text, /at most 64 KiB/);
  assert.deepEqual(await run(7), []);
  workspace.isTrusted = false;
  assert.deepEqual(await run('echo 1'), []);
  workspace.isTrusted = true;
  await page.webview.send({ type: 'edit', code: 'echo "try me"' });
  assert.deepEqual(opened.at(-1), { language: 'kscript', content: 'echo "try me"' });
  for (const message of [{ type: 'api', path: '/api/run' }, { type: 'open', href: 'command:kscript.run' },
    { type: 'edit', code: 'x'.repeat(65537) }, { type: 'goto', location: { uri: 'file:///outside' } }]) {
    await page.webview.send(message);
  }
  assert.equal(opened.length, 2);
  assert(!executed.includes('kscript.run'));
  assert.equal(page.title, 'for · KScript Docs');
  await pane.send({ type: 'search', query: '' });
  await follow(member);

  const highlight = text => registered.inline.provideInlineCompletionItems(doc, member,
    { selectedCompletionInfo: { range: link.originSelectionRange, text } });
  highlight('domain');
  highlight('local');
  for (let n = 0; state().key !== 'builtin:email.local' && n < 100; ++n) await sleep(10);
  assert.equal(state().key, 'builtin:email.local');
  assert.match(state().status, /Following the suggestion list/);
  await pane.send({ type: 'pin' });
  highlight('domain');
  assert.equal(state().key, 'builtin:email.local');

  change('/// </script><img src="evil"> & [link](command:kscript.run)\nfn check(n: int): bool => n < 2\necho check(1)');
  await follow(new Position(2, 8));
  assert.match(pane.html, /&lt;\/script&gt;&lt;img src=&quot;evil&quot;&gt; &amp;/);
  assert.match(pane.html, /n &lt; 2/);
  secured(pane.html);
  change('echo 1');
  await pane.send({ type: 'goto' });
  assert.equal(opened.length, 2, 'stale definitions ignored');
  workspace.isTrusted = false;
  await pane.send({ type: 'edit', code: 'echo 1' });
  assert.equal(opened.length, 2);
  workspace.isTrusted = true;
  page.dispose();
  view.dispose();
  assert.equal(state().visible, false);
  console.log('KScript native Docs pane, webview, popup and navigation checks passed');
};
