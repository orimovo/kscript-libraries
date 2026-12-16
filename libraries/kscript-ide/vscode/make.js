'use strict';
// The original KScript Make pane, backed by the native CLI's structured
// responses. Never open a file merely because webview content requested it.
const vscode = require('vscode');
const path = require('node:path');
const fs = require('node:fs/promises');
const { randomBytes } = require('node:crypto');
const MAKE_VIEW = 'kscript.makePane';

const MAKE_CSS = `
body { padding: 0 8px 12px; color: var(--vscode-foreground); font-family: var(--vscode-font-family); font-size: var(--vscode-font-size); }
label.hidden { position: absolute; left: -9999px; }
input[type=search], input[type=text] { width: 100%; box-sizing: border-box; padding: 4px 6px; color: var(--vscode-input-foreground); background: var(--vscode-input-background); border: 1px solid var(--vscode-input-border, transparent); outline-color: var(--vscode-focusBorder); font: inherit; }
input[type=search] { margin: 8px 0 6px; }
.section { margin: 10px 0 2px; font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--vscode-descriptionForeground); }
button.type { display: block; width: 100%; text-align: left; padding: 4px 6px; border: 0; background: none; color: inherit; font: inherit; cursor: pointer; border-radius: 3px; }
button.type:hover, button.type.open { background: var(--vscode-list-hoverBackground); }
button:focus-visible { outline: 1px solid var(--vscode-focusBorder); }
.name { font-family: var(--vscode-editor-font-family); color: var(--vscode-symbolIcon-classForeground, var(--vscode-foreground)); }
.summary { display: block; font-size: 12px; color: var(--vscode-descriptionForeground); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
form { margin: 4px 0 10px; padding: 8px; border-radius: 3px; background: var(--vscode-editorWidget-background); display: grid; gap: 8px; }
form .usage { font-family: var(--vscode-editor-font-family); font-size: 12px; color: var(--vscode-descriptionForeground); overflow-wrap: anywhere; }
form label { display: grid; gap: 3px; font-size: 12px; }
form label.flag { display: flex; gap: 6px; align-items: flex-start; }
form .hint { color: var(--vscode-descriptionForeground); }
form .buttons { display: flex; gap: 6px; }
form button { padding: 4px 12px; border: 0; border-radius: 2px; font: inherit; cursor: pointer; color: var(--vscode-button-foreground); background: var(--vscode-button-background); }
form button:hover { background: var(--vscode-button-hoverBackground); }
.result { font-size: 12px; white-space: pre-wrap; }
.result.error { color: var(--vscode-errorForeground); }
.result a { cursor: pointer; }
.empty { color: var(--vscode-descriptionForeground); margin: 8px 2px; }
`;

/** The Make view: a search box and the types, drawn by its script from the list the extension sends. */
function makeHtml({ nonce, cspSource }) {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}';">
<style>${MAKE_CSS}</style>
</head>
<body>
<label class="hidden" for="query">Search what kscript make can make</label>
<input id="query" type="search" placeholder="Search: model, migration, test, route">
<div id="types"><p class="empty">Loading what kscript make can make…</p></div>
<script nonce="${nonce}">
(function () {
  const vscode = acquireVsCodeApi();
  const input = document.getElementById('query');
  const list = document.getElementById('types');
  const state = vscode.getState() || {};
  let types = [];
  let open = state.open || null;
  let error = null;
  const results = {};
  function esc(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
  function matches(t, words) {
    const text = (t.type + ' ' + t.section + ' ' + (t.description || '')).toLowerCase();
    return words.every(function (w) { return text.indexOf(w) >= 0; });
  }
  function form(t) {
    let html = '<form data-type="' + esc(t.type) + '"><div class="usage">' + esc(t.usage) + '</div>';
    html += '<label>Name<input type="text" name="__name" required placeholder="' + esc((t.usage.split(' ')[3] || '<name>')) + '"></label>';
    (t.options || []).forEach(function (o) {
      if (o.flag) html += '<label class="flag"><input type="checkbox" name="' + esc(o.name) + '"><span>--' + esc(o.name) + ' <span class="hint">' + esc(o.description) + '</span></span></label>';
      else html += '<label>--' + esc(o.name) + ' <span class="hint">' + esc(o.description) + '</span><input type="text" name="' + esc(o.name) + '"></label>';
    });
    html += '<div class="buttons"><button type="submit">Make ' + esc(t.type) + '</button></div>';
    const r = results[t.type];
    if (r) {
      html += '<div class="result' + (r.ok ? '' : ' error') + '">' + esc(r.message);
      (r.files || []).forEach(function (f) { html += '\\n<a data-file="' + esc(f) + '">' + esc(f) + '</a>'; });
      html += '</div>';
    }
    return html + '</form>';
  }
  function draw() {
    if (error) { list.innerHTML = '<p class="empty">' + esc(error) + '</p>'; return; }
    const words = input.value.toLowerCase().split(/\\s+/).filter(Boolean);
    const shown = types.filter(function (t) { return matches(t, words); });
    if (!shown.length) { list.innerHTML = '<p class="empty">' + (types.length ? 'Nothing kscript make makes matches. Try model, page or test.' : 'Loading what kscript make can make…') + '</p>'; return; }
    let html = '';
    let section = null;
    shown.forEach(function (t) {
      if (t.section !== section) { section = t.section; html += '<div class="section">' + esc(section) + '</div>'; }
      html += '<button class="type' + (open === t.type ? ' open' : '') + '" data-type="' + esc(t.type) + '" aria-expanded="' + (open === t.type) + '"><span class="name">' + esc(t.type) + '</span><span class="summary" title="' + esc(t.description) + '">' + esc(t.description) + '</span></button>';
      if (open === t.type) html += form(t);
    });
    list.innerHTML = html;
    const name = list.querySelector('form input[name=__name]');
    if (name && document.activeElement !== input) name.focus();
  }
  input.value = state.query || '';
  input.addEventListener('input', function () { vscode.setState({ query: input.value, open: open }); draw(); });
  input.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    const first = list.querySelector('button.type');
    if (first) first.click();
  });
  list.addEventListener('click', function (e) {
    const file = e.target.closest('a[data-file]');
    if (file) { vscode.postMessage({ type: 'openFile', file: file.dataset.file }); return; }
    const b = e.target.closest('button.type');
    if (!b) return;
    open = open === b.dataset.type ? null : b.dataset.type;
    vscode.setState({ query: input.value, open: open });
    draw();
  });
  list.addEventListener('submit', function (e) {
    e.preventDefault();
    const f = e.target;
    const options = {};
    let name = '';
    Array.prototype.forEach.call(f.elements, function (el) {
      if (!el.name) return;
      if (el.name === '__name') name = el.value.trim();
      else options[el.name] = el.type === 'checkbox' ? el.checked : el.value;
    });
    if (!name) { f.querySelector('input[name=__name]').focus(); return; }
    results[f.dataset.type] = { ok: true, message: 'Making…' };
    draw();
    vscode.postMessage({ type: 'make', kind: f.dataset.type, name: name, options: options });
  });
  window.addEventListener('message', function (event) {
    const m = event.data;
    if (!m) return;
    if (m.type === 'types') { types = m.types || []; error = m.error || null; draw(); }
    if (m.type === 'made') { results[m.kind] = m; draw(); }
  });
  vscode.postMessage({ type: 'ready' });
})();
</script>
</body>
</html>`;
}

function projectFolder() {
  const { workspace, window } = vscode;
  const doc = window.activeTextEditor?.document;
  const dir = doc ? workspace.getWorkspaceFolder(doc.uri) : workspace.workspaceFolders?.[0];
  return workspace.isTrusted && dir?.uri.scheme === 'file' ? dir.uri.fsPath : undefined;
}

async function generate(invoke, cwd, kind, name) {
  // The CLI searches ancestors for a project. An editor must never select
  // an enclosing project implicitly when only its subfolder is open.
  const manifest = await fs.lstat(path.join(cwd, 'kscript.json')).catch(() => undefined);
  if (!manifest?.isFile() || projectFolder() !== cwd) {
    throw new Error('Open the project folder containing kscript.json.');
  }
  if (typeof name !== 'string' || !/^[A-Za-z][A-Za-z0-9]{0,63}$/.test(name)) {
    throw new Error('Use a name such as BlogPost.');
  }
  const result = await invoke(['make', kind, name], cwd);
  if (projectFolder() !== cwd || path.relative(cwd, result.directory) !== '') {
    throw new Error('Project folder changed. Check the generated files.');
  }
  return result.files;
}

async function openGenerated(cwd, file) {
  if (!cwd || typeof file !== 'string' || !/^(?:[a-z_]+\/)+[a-z0-9-]+(?:\.test)?\.kscript$/.test(file)) return;
  let full = cwd;
  for (const part of file.split('/')) {
    full = path.join(full, part);
    const entry = await fs.lstat(full).catch(() => undefined);
    if (!entry || !(part === path.basename(file) ? entry.isFile() : entry.isDirectory())) return;
  }
  if (projectFolder() === cwd) await vscode.window.showTextDocument(vscode.Uri.file(full));
}

function registerMake(context, invoke) {
  const { workspace, window, commands } = vscode;
  let view, revision = 0;
  let types = [];
  const made = new Map();

  async function refresh() {
    const current = ++revision;
    const cwd = projectFolder();
    types = [];
    made.clear();
    if (!view) return;
    try {
      if (!cwd) throw new Error('Open a trusted local project.');
      const { templates } = await invoke(['make', '--list'], cwd);
      if (current !== revision || cwd !== projectFolder() || !view) return;
      types = templates.map(t => ({
        type: t.type, description: t.description,
        section: t.path.split('/')[0].replace(/^_/, ''),
        usage: 'kscript make ' + t.type + ' Name', options: [],
      })).sort((a, b) => a.section.localeCompare(b.section));
      await view.webview.postMessage({type: 'types', types});
    } catch (error) {
      if (revision === current) await view?.webview.postMessage({type: 'types', error: error.message});
    }
  }

  async function receive(message) {
    const cwd = projectFolder();
    if (!view || !message || !workspace.isTrusted) return;
    if (message.type === 'ready') return refresh();
    if (!cwd) return;
    if (message.type === 'openFile' && made.get(message.file) === cwd) return openGenerated(cwd, message.file);
    const kind = message.kind;
    if (message.type !== 'make' || !types.some(t => t.type === kind)) return;
    const current = revision;
    try {
      const files = await generate(invoke, cwd, kind, message.name);
      if (revision !== current || projectFolder() !== cwd || !view) return;
      for (const file of files) made.set(file, cwd);
      await view.webview.postMessage({type:'made', kind, ok:true, files, message:'Created'});
      if (files.length) await openGenerated(cwd, files[0]);
    } catch (error) {
      if (revision === current) await view?.webview.postMessage({type:'made', kind, ok:false, message:error.message});
    }
  }

  context.subscriptions.push(
    window.registerWebviewViewProvider(MAKE_VIEW, {
      resolveWebviewView(panel) {
        view = panel;
        panel.webview.options = { enableScripts: true, localResourceRoots: [] };
        panel.webview.onDidReceiveMessage(receive);
        panel.webview.html = makeHtml({ nonce: randomBytes(24).toString('hex'), cspSource: panel.webview.cspSource });
        panel.onDidDispose(() => { if (view === panel) { ++revision; view = undefined; made.clear(); } });
      },
    }, { webviewOptions: { retainContextWhenHidden: true } }),
    commands.registerCommand('kscript.make.refresh', refresh),
    workspace.onDidChangeWorkspaceFolders(refresh));
}

module.exports = { registerMake, makeHtml, projectFolder, generate, openGenerated };
