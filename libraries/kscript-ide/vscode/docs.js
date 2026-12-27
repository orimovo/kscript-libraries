'use strict';

// Adapted from the original VS Code extension's src/docs.js and KScript.Docs
// assets. The native LSP sends plain text. Only this extension creates markup,
// scripts, command links and navigation targets.
const vscode = require('vscode');
const { commands, window, workspace } = vscode;
const { randomBytes } = require('node:crypto');
const fs = require('node:fs');
const { snippets, example } = require('./helpers');
const { range: toRange } = require('./providers');
const { runExample } = require('./run');

const POPUP_COMMAND = 'kscript.docs.popup';
const OPEN_COMMAND = 'kscript.docs.open';
const PANE_VIEW = 'kscript.docsPane';
// How long the caret rests on a name before the pane follows it, so moving through code doesn't flicker the pane.
const FOLLOW_DELAY = 300;
// A suggestion list counts as open for this long after its highlighted item last changed.
const SUGGESTION_HOLD = 600;
const PREVIEW_LINES = 8;

/** A command link for Markdown: [text](command:id?args). */
function commandLink(text, command, args) {
  return `[${text}](command:${command}?${encodeURIComponent(JSON.stringify(args))})`;
}

function escapeHtml(text) {
  return String(text ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// The docs site's colours follow the editor's theme, so the page looks like part of VS Code.
const THEME_CSS = `
:root, :root[data-theme="dark"], :root[data-theme="light"] {
  --bg: var(--vscode-editor-background);
  --bg-soft: var(--vscode-sideBar-background, var(--vscode-editor-background));
  --bg-code: var(--vscode-textCodeBlock-background, var(--vscode-editorWidget-background));
  --fg: var(--vscode-editor-foreground);
  --fg-soft: var(--vscode-descriptionForeground);
  --fg-faint: var(--vscode-disabledForeground, var(--vscode-descriptionForeground));
  --border: var(--vscode-panel-border, var(--vscode-widget-border, rgba(128,128,128,.35)));
  --accent: var(--vscode-textLink-foreground);
  --accent-soft: var(--vscode-editor-selectionHighlightBackground, transparent);
  --accent-fg: var(--vscode-button-foreground);
  --sans: var(--vscode-font-family);
  --mono: var(--vscode-editor-font-family);
}
body { background: var(--bg); color: var(--fg); font: 14px/1.6 var(--sans); --radius: 10px; margin: 0; }
pre, code { font-family: var(--mono); }
.doc p { white-space: pre-wrap; }
.doc h1 { font-size: 2.15rem; line-height: 1.2; letter-spacing: -.02em; overflow-wrap: anywhere; }
.doc h2 { font-size: 1.35em; margin: 1.4em 0 .6em; }
.doc button:focus-visible { outline: 1px solid var(--vscode-focusBorder); }
.doc .related { border: 0; background: none; color: var(--accent); font: inherit; font-family: var(--mono); padding: 0; cursor: pointer; }
.doc .related:hover { text-decoration: underline; }
.code { margin: 0 0 1.2em; border: 1px solid var(--border); border-radius: var(--radius); background: var(--bg-code); overflow: hidden; }
button.link { border: 0; background: none; color: var(--fg-soft); font: inherit; font-size: 12px; padding: 3px 7px; border-radius: 6px; cursor: pointer; }
button.link:hover { color: var(--fg); background: var(--bg); }
.code pre { margin: 0; padding: 14px 16px; overflow-x: auto; font-size: 13.5px; line-height: 1.6; tab-size: 2; }
.try { margin: 0 0 1.4em; }
.try.live { border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; background: var(--bg-code); }
.try-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 6px 8px; border-bottom: 1px solid var(--border); background: var(--bg-soft); }
.try-bar .spacer { flex: 1; }
.try-bar .title { font-size: 12px; font-weight: 600; color: var(--fg-faint); margin-left: 4px; }
.run { display: inline-flex; align-items: center; gap: 6px; border: 0; background: var(--accent); color: var(--accent-fg); font: inherit; font-size: 13px; font-weight: 650; padding: 5px 14px; border-radius: 7px; cursor: pointer; }
.editor { position: relative; font-size: 13.5px; line-height: 1.6; }
.editor pre, .editor textarea { margin: 0; padding: 14px 16px; font: inherit; font-family: var(--mono); line-height: inherit; tab-size: 2; white-space: pre; overflow: hidden; border: 0; letter-spacing: 0; word-spacing: 0; }
.editor:focus-within { box-shadow: inset 0 0 0 2px var(--accent-soft); }
.editor textarea { display: block; box-sizing: border-box; width: 100%; resize: vertical; overflow: auto; color: var(--fg); background: transparent; min-height: 72px; }
.try .run { white-space: nowrap; }
main.doc { max-width: 860px; margin: 0 auto; padding: 20px 32px 48px; }
.entry-kind { display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 10px; background: var(--vscode-badge-background); color: var(--vscode-badge-foreground); }
.entry-title { font-family: var(--mono); margin: 8px 0 12px; }
.signature code { font-style: italic; }
.try .run { background: var(--vscode-button-background); color: var(--vscode-button-foreground); }
.try .run:hover { background: var(--vscode-button-hoverBackground); }
.try output pre { margin: 0; padding: 10px 16px; border-top: 1px solid var(--border); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 20em; overflow: auto; }
.ks-tip { position: fixed; z-index: 1000; max-width: calc(100vw - 8px); box-sizing: border-box; padding: 3px 7px; font: 12px/1.4 var(--vscode-font-family); color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground)); background: var(--vscode-editorHoverWidget-background, var(--bg)); border: 1px solid var(--vscode-editorHoverWidget-border, var(--border)); border-radius: 3px; box-shadow: 0 2px 8px var(--vscode-widget-shadow, rgba(0,0,0,.3)); pointer-events: none; overflow-wrap: anywhere; }
.ks-tip[hidden] { display: none; }
`;

// The pane's own look, over the docs site's stylesheet when a page is showing.
const PANE_CSS = `
html, body { background: transparent; }
body { padding: 0 8px 12px; color: var(--vscode-foreground); font-family: var(--vscode-font-family); font-size: var(--vscode-font-size); }
label.hidden { position: absolute; left: -9999px; }
input { width: 100%; box-sizing: border-box; margin: 8px 0 6px; padding: 4px 6px; color: var(--vscode-input-foreground); background: var(--vscode-input-background); border: 1px solid var(--vscode-input-border, transparent); outline-color: var(--vscode-focusBorder); }
.follow { display: flex; align-items: center; gap: 6px; margin: 0 0 8px; padding-bottom: 8px; border-bottom: 1px solid var(--vscode-panel-border, rgba(128,128,128,.35)); font-size: 12px; color: var(--vscode-descriptionForeground); }
.follow .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--vscode-testing-iconPassed, #4fc38a); flex: none; }
.follow.paused .dot { background: var(--vscode-descriptionForeground); }
.follow .status { flex: 1; }
.follow button, .actions button { padding: 2px 8px; color: var(--vscode-button-secondaryForeground); background: var(--vscode-button-secondaryBackground); border: 0; border-radius: 2px; font: inherit; cursor: pointer; }
.follow button:hover, .actions button:hover { background: var(--vscode-button-secondaryHoverBackground); }
.group { margin: 10px 0 2px; font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--vscode-descriptionForeground); }
button.result { display: block; width: 100%; text-align: left; padding: 4px 6px; border: 0; background: none; color: inherit; font: inherit; cursor: pointer; border-radius: 3px; }
button.result:hover, button.result:focus { background: var(--vscode-list-hoverBackground); outline: none; }
button:focus-visible { outline: 1px solid var(--vscode-focusBorder); }
.name { font-family: var(--vscode-editor-font-family); color: var(--vscode-symbolIcon-classForeground, var(--vscode-foreground)); }
.kind { margin-left: 6px; font-size: 11px; color: var(--vscode-descriptionForeground); }
.summary { display: block; font-size: 12px; color: var(--vscode-descriptionForeground); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.empty { color: var(--vscode-descriptionForeground); margin: 8px 2px; }
html, body { overflow-x: hidden; }
main.doc.pane-doc { max-width: none; margin: 0; padding: 0 2px 16px; font-size: 13px; line-height: 1.55; overflow-wrap: break-word; }
main.doc.pane-doc p { margin: 0 0 10px; }
main.doc.pane-doc .try, main.doc.pane-doc .code { margin: 0 0 12px; }
main.doc.pane-doc .signature pre { white-space: pre-wrap; }
main.doc.pane-doc .editor { font-size: 12.5px; }
main.doc.pane-doc .editor pre, main.doc.pane-doc .editor textarea { padding: 10px 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
main.doc.pane-doc .entry-title { font-size: 18px; margin: 6px 0 8px; }
main.doc.pane-doc h2 { font-size: 14px; }
.own pre, .own code { font-family: var(--vscode-editor-font-family); }
.own pre { padding: 8px 10px; overflow-x: auto; background: var(--vscode-textCodeBlock-background); border-radius: 3px; }
.defined { margin: 14px 0 6px; font-size: 12px; color: var(--vscode-descriptionForeground); }
.hint { font-size: 12px; color: var(--vscode-descriptionForeground); }
.actions { display: flex; gap: 6px; margin-top: 12px; }
body.searching .doc, body:not(.searching) #results { display: none; }
summary { cursor: pointer; overflow-wrap: anywhere; }
details details { margin: 6px 0; }
`;

/** Text without snippet placeholders: what a suggestion inserts, as VS Code reports the highlighted one. */
function insertedText(item) {
  const text = item.insertText;
  if (typeof text === 'string') return text;
  if (text && typeof text.value === 'string') return text.value.replace(/\$\{\d+(?::([^}]*))?\}|\$\d+/g, (m, inner) => inner || '');
  return itemLabel(item);
}

function itemLabel(item) {
  return typeof item.label === 'string' ? item.label : item.label.label;
}

/** The suggestion VS Code has highlighted, from the text it says that suggestion would insert. */
function matchSuggestion(items, text) {
  if (!items || !text) return undefined;
  return items.find((item) => insertedText(item) === text)
    || items.find((item) => itemLabel(item) === text)
    || items.find((item) => text.startsWith(itemLabel(item) + '('));
}

/** A declaration's first lines, to the line that closes it, as the pane previews them. */
function declarationPreview(lines) {
  const indent = (line) => line.length - line.trimStart().length;
  const first = lines[0] || '';
  const taken = [];
  for (const line of lines) {
    taken.push(line);
    if (taken.length > 1 && line.trim() === '}' && indent(line) <= indent(first)) break;
    if (taken.length === 1 && !first.trimEnd().endsWith('{')) break;
    if (taken.length === PREVIEW_LINES) {
      taken.push(' '.repeat(indent(first) + 2) + '...');
      break;
    }
  }
  const strip = indent(first);
  return taken.map((line) => line.slice(Math.min(strip, indent(line)))).join('\n');
}

/** Search results grouped as the pane lists them: names first, then guides. */
function groupResults(results) {
  const names = results.filter((r) => !String(r.name).startsWith('/'));
  const guides = results.filter((r) => String(r.name).startsWith('/'));
  const groups = [];
  if (names.length) groups.push({ title: 'Reference', items: names });
  if (guides.length) groups.push({ title: 'Guides', items: guides });
  return groups;
}

function webviewMain() {
  const vscode = acquireVsCodeApi();

  // A button's tooltip, drawn inside the view: a narrow pane cut the browser's own tooltip off at its edge.
  const tip = document.createElement('div');
  tip.className = 'ks-tip';
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  document.body.appendChild(tip);
  let tipped;
  function hideTip() { tip.hidden = true; tipped = undefined; }
  function showTip(el) {
    if (el.hasAttribute('title')) {
      el.dataset.tip = el.getAttribute('title');
      el.removeAttribute('title');
    }
    if (!el.dataset.tip) return hideTip();
    tipped = el;
    tip.textContent = el.dataset.tip;
    tip.hidden = false;
    const box = el.getBoundingClientRect();
    const width = tip.offsetWidth, height = tip.offsetHeight;
    const left = Math.max(4, Math.min(box.left + box.width / 2 - width / 2, window.innerWidth - width - 4));
    const below = box.bottom + 6;
    tip.style.left = left + 'px';
    tip.style.top = (below + height > window.innerHeight - 4 ? Math.max(4, box.top - height - 6) : below) + 'px';
  }
  document.addEventListener('mouseover', function (event) {
    const el = event.target.closest && event.target.closest('[title], [data-tip]');
    if (el === tipped) return;
    if (el) showTip(el); else hideTip();
  });
  document.addEventListener('focusin', function (event) {
    const el = event.target.closest && event.target.closest('[title], [data-tip]');
    if (el && event.target.matches(':focus-visible')) showTip(el); else hideTip();
  });
  document.addEventListener('mouseleave', hideTip);
  document.addEventListener('click', hideTip, true);
  window.addEventListener('scroll', hideTip, true);

  document.addEventListener('click', function (event) {
    const b = event.target.closest('button');
    if (!b) return;
    if (b.dataset.open) vscode.postMessage({ type: 'open', name: b.dataset.open });
    else if (b.dataset.related) vscode.postMessage({ type: 'related', name: b.dataset.related });
    else if (b.id === 'goto') vscode.postMessage({ type: 'goto' });
    else if (b.id === 'pin') vscode.postMessage({ type: 'pin' });
    else if (b.id === 'follow') {
      clearTimeout(timer);
      input.value = '';
      vscode.setState({ query: '' });
      searching();
      vscode.postMessage({ type: 'follow' });
    } else if (b.id === 'run') {
      show('Running…');
      vscode.postMessage({ type: 'run', code: document.getElementById('example').value });
    } else if (b.id === 'edit') {
      vscode.postMessage({ type: 'edit', code: document.getElementById('example').value });
    } else if (b.id === 'reset') {
      const editor = document.getElementById('example');
      editor.value = editor.defaultValue;
    }
  });

  // Output is only ever text, and only for the code that is still shown.
  function show(text) {
    const pre = document.getElementById('run-output');
    if (!pre) return;
    pre.textContent = text;
    pre.hidden = false;
  }
  window.addEventListener('message', function (event) {
    const m = event.data;
    if (m?.type === 'ran' && document.getElementById('example')?.value === m.code) show(m.text);
  });

  const input = document.getElementById('query');
  if (!input) return;
  const results = document.getElementById('results');
  const state = vscode.getState() || {};
  let timer;
  function searching() { document.body.classList.toggle('searching', !!input.value.trim()); }
  input.value = state.query || '';
  searching();
  input.addEventListener('input', function () {
    results.replaceChildren();
    searching();
    clearTimeout(timer);
    vscode.setState({ query: input.value });
    timer = setTimeout(function () { vscode.postMessage({ type: 'search', query: input.value }); }, 120);
  });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { const first = results.querySelector('button'); if (first) { first.focus(); e.preventDefault(); } }
    if (e.key === 'Enter') { const first = results.querySelector('button'); if (first) first.click(); }
  });
  results.addEventListener('keydown', function (e) {
    const b = e.target.closest('button');
    if (!b) return;
    const all = Array.from(results.querySelectorAll('button'));
    const i = all.indexOf(b);
    if (e.key === 'ArrowDown' && all[i + 1]) { all[i + 1].focus(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { (all[i - 1] || input).focus(); e.preventDefault(); }
  });

  function append(parent, tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    parent.appendChild(el);
    return el;
  }
  window.addEventListener('message', function (event) {
    const m = event.data;
    if (m?.type === 'status') document.getElementById('status').textContent = m.status;
    if (m?.type === 'focus') { input.focus(); input.select(); }
    if (m?.type !== 'results' || m.query !== input.value) return;
    results.replaceChildren();
    if (!m.query.trim()) return;
    if (!m.groups.length) append(results, 'p', 'empty', 'Nothing in the docs matches. Try a type, statement or method name.');
    for (const group of m.groups) {
      append(results, 'div', 'group', group.title);
      for (const entry of group.items) {
        const button = append(results, 'button', 'result', '');
        button.dataset.open = entry.name;
        button.title = entry.summary;
        append(button, 'span', 'name', entry.title);
        append(button, 'span', 'kind', entry.kind);
        append(button, 'span', 'summary', entry.summary);
      }
    }
  });
  if (input.value) vscode.postMessage({ type: 'search', query: input.value });
}

// Add small examples and explanations to the installed CLI's signatures.
// Only the CLI determines which native types, properties and methods exist.
const notes = new Map([
  ['int', ['Integer', 'A whole number. Use an int annotation to check assignments and parameters.', 'let']],
  ['bool', ['Boolean', 'A true or false value. Use a condition to choose a branch.', 'if']],
  ['string', ['String', 'Double quotes support interpolation. Single quotes keep braces literal.', 'echo']],
  ['money', ['Money', 'An exact amount in minor units with a currency. Multiply by an integer to keep that currency.', 'money']],
  ['email', ['Email address', 'An email annotation checks the address and normalises its domain.', 'email']],
  ['list', ['List', 'A collection of values. Visit them in order with a for loop.', 'for']],
  ['main', ['Program entry point', 'The CLI starts here when automatic main is enabled. Imported modules do not start another program.', 'main']],
  ['fn', ['Function', 'Declare parameter types and the type of the returned value.', 'fn']],
  ['import', ['Module import', 'Use KScript: Add Import to select a local source file or a declared package.', 'import']],
]);
const demos = new Map([
  ['email.domain', example('email') + '\necho contact.domain  // example.com'],
  ['email.local', example('email') + '\necho contact.local   // Joan'],
  ['money.amount', example('money') + '\necho price.amount'],
  ['money.currency', example('money') + '\necho price.currency'],
  ['string.length', 'echo "KScript".length  // 7'],
  ['string->trim', 'echo "  KScript  "->trim()'],
  ['list->count', 'echo [1, 2, 3]->count(fn(x) => x > 1)  // 2'],
  ['int->divFloor', 'echo (-7)->divFloor(3)  // -3'],
]);
const guides = new Map(snippets.map(s => [s.prefix, s.description]));
const nativeName = /^[A-Za-z_]\w*(?:\[\])?(?:(?:\.|->)[A-Za-z_]\w*)?$/;
const guideName = '/guide/';
const nativeKind = d => d.name.includes('->') ? 'method' : d.parameters ? 'function' :
  d.name.includes('.') ? 'property' : 'type';
const validName = name => typeof name === 'string' && name.length <= 128 && nativeName.test(name);

function enrich(entry, topic) {
  const [heading, note, prefix] = notes.get(topic) || [];
  const sample = demos.get(topic) || example(prefix || topic);
  return { ...entry, heading, note, sample };
}

function guide(prefix) {
  if (!guides.has(prefix)) return;
  return enrich({
    name: guideName + prefix, title: prefix, kind: 'example', summary: guides.get(prefix),
  }, prefix);
}

function nativeEntry(data) {
  if (!validName(data?.name)) return;
  const { name, signature, description: summary } = data;
  const kind = nativeKind(data);
  const receiver = name.split(/->|\./)[0];
  const related = receiver === name ? [] : [receiver.replace(/\[\]$/, '')];
  return enrich({ name, title: name, signature, summary, kind, related }, name);
}

function ownEntry(signature, summary, label) {
  const match = /^(?:export\s+)?(let|var|const|fn|type|interface|enum)\s+(\w+)/.exec(signature);
  const type = /:\s*(\w+)\??$/.exec(signature)?.[1];
  const title = match ? match[2] + (match[1] === 'fn' ? '()' : '') : label;
  const kind = match ? 'Your ' + ({ fn: 'function', let: 'binding', var: 'variable', const: 'constant' }[match[1]] || match[1]) : 'Suggestion';
  const topic = type && !['fn', 'interface', 'type', 'enum'].includes(match?.[1]) ? type : match?.[1] || label;
  return enrich({ kind, title, signature, summary, related: notes.has(topic) ? [topic] : [] }, topic);
}

function popupMarkdown(entry) {
  const link = commandLink('Open full page', OPEN_COMMAND, [entry.name]);
  // Only a validated native name or a bundled guide gets a command link.
  // Escaping Markdown keeps plain LSP descriptions out of that trust boundary.
  const plain = s => String(s).replace(/[\\`*_{}[\]()#+!<>|]/g, '\\$&');
  const lines = [`**${plain(entry.title)}** · ${entry.kind}  ${link}`, ''];
  if (entry.signature) lines.push('```kscript', String(entry.signature).replaceAll('`', 'ˋ'), '```', '');
  for (const text of [entry.summary, entry.note]) if (text) lines.push(plain(text), '');
  if (entry.sample) lines.push('```kscript', entry.sample, '```', '');
  lines.push('---', '', `${link}${entry.sample ? ' to edit the example' : ''} · Esc closes`);
  return lines.join('\n');
}

function codeHtml(source, cls = '') {
  return `<div class="code${cls}" data-lang="kscript"><pre><code>${escapeHtml(source)}</code></pre></div>`;
}

function exampleHtml(sample) {
  return `<h2>Example</h2>
<div class="try live">
<div class="try-bar"><span class="title">KScript</span><span class="spacer"></span>
<button class="link" id="reset" title="Restore this example">Reset</button>
<button class="link" id="edit" title="Open as an untitled KScript file">Open in editor</button>
<button class="run" id="run" title="Run with no rights: no files, network, environment or programs">Run</button></div>
<div class="editor"><textarea aria-label="KScript example" spellcheck="false" id="example" rows="${sample.split('\n').length + 1}">${escapeHtml(sample)}</textarea></div>
<output aria-live="polite"><pre id="run-output" hidden></pre></output>
</div>`;
}

function entryHtml(entry, pane) {
  const parts = [
    `<main class="doc${pane ? ' pane-doc' : ''}${entry.location ? ' own' : ''}">`,
    `<span class="entry-kind">${escapeHtml(entry.kind)}</span>`,
    `<h1 class="entry-title">${escapeHtml(entry.title)}</h1>`,
  ];
  if (entry.signature) parts.push(codeHtml(entry.signature, ' signature'));
  if (entry.summary) parts.push(`<p>${escapeHtml(entry.summary)}</p>`);
  if (entry.heading) parts.push(`<h2>${escapeHtml(entry.heading)}</h2><p>${escapeHtml(entry.note)}</p>`);
  if (entry.location) {
    if (!entry.summary) parts.push('<p class="hint">No doc comment yet. Write /// above it and it shows here.</p>');
    parts.push(`<div class="defined">Defined in ${escapeHtml(entry.where)}</div>`, codeHtml(entry.preview),
      '<div class="actions"><button id="goto">Go to definition</button></div>');
  }
  if (entry.sample) parts.push(exampleHtml(entry.sample));
  if (entry.related?.length) {
    parts.push('<h2>See also</h2>', entry.related.map(name =>
      `<button class="related" data-related="${escapeHtml(name)}">${escapeHtml(name)}</button>`).join(' · '));
  }
  if (pane && entry.name) parts.push(`<div class="actions"><button data-open="${escapeHtml(entry.name)}">Open full page</button></div>`);
  parts.push('</main>');
  return parts.join('\n');
}

function quickReference() {
  return '<details><summary>Quick reference</summary>' + snippets.map(s =>
    `<details><summary><code>${escapeHtml(s.prefix)}</code> · ${escapeHtml(s.description)}</summary>` +
    codeHtml(example(s.prefix)) + `<button class="related" data-open="${guideName}${escapeHtml(s.prefix)}">Open full page</button></details>`
  ).join('') + '</details>';
}

function webviewHtml(title, body, pane) {
  const nonce = randomBytes(24).toString('base64');
  const kind = window.activeColorTheme?.kind;
  const dark = !vscode.ColorThemeKind || (kind !== vscode.ColorThemeKind.Light && kind !== vscode.ColorThemeKind.HighContrastLight);
  return `<!DOCTYPE html>
<html lang="en" data-theme="${dark ? 'dark' : 'light'}" data-format="kscript">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
<style nonce="${nonce}">${THEME_CSS}${pane ? PANE_CSS : ''}</style>
</head>
<body>
${body}
<script nonce="${nonce}">(${webviewMain.toString()})();</script>
</body>
</html>`;
}

function paneHtml(entry, status, paused) {
  const button = paused ? '<button id="follow">Follow</button>' : '<button id="pin" title="Keep this page while you work">Pin</button>';
  const intro = '<main class="doc pane-doc"><p class="empty">Put the caret on a function, method, statement or type to see its docs here, or search for one. Click a result to open its page.</p></main>';
  return webviewHtml('KScript Docs', `<label class="hidden" for="query">Search the KScript docs</label>
<input id="query" type="search" maxlength="128" placeholder="Search docs: email, echo, ->count">
<div class="follow${paused ? ' paused' : ''}"><span class="dot"></span><span class="status" id="status">${escapeHtml(status)}</span>${button}</div>
<div id="results" aria-live="polite"></div>
${entry ? entryHtml(entry, true) : intro}
<section class="doc">${quickReference()}</section>`, true);
}

function pageHtml(entry) {
  return webviewHtml(entry.title, entryHtml(entry, false), false);
}

const samePosition = (a, b) => a?.line === b?.line && a?.character === b?.character;
const pt = p => ({ line: p.line, character: p.character });
const at = (doc, position) => ({ textDocument: { uri: doc.uri.toString() }, position: pt(position) });
const SUGGESTION = 'Following the suggestion list · ↑ ↓ to change';
const options = { enableScripts: true, localResourceRoots: [] };

function registerDocs(context, executable) {
  let connection, paneView, panel, shown, popup, jump, timer;
  let revision = 0;
  let searchRevision = 0;
  let pageRevision = 0;
  let lastSuggestion = 0;
  let pinned = false;
  let searching = false;
  let suggestions = [];
  const current = (doc, version) => workspace.isTrusted && !doc.isClosed && doc.version === version
    && connection?.documents.get(doc.uri.toString()) === doc;
  const following = () => workspace.isTrusted && paneView?.visible && !pinned && !searching;
  const request = (method, params) => workspace.isTrusted && connection?.server.request(method, params);

  // Keywords have no docsAt record. Match the LSP's token at this exact span
  // before using a bundled statement example, so comments and strings stay inert.
  async function lookup(doc, position) {
    const params = at(doc, position);
    const found = await request('kscript/docsAt', params);
    if (validName(found?.name)) return found;
    const keyword = connection?.keyword;
    if (keyword == null || keyword < 0) return;
    const word = doc.getWordRangeAtPosition(position, /[A-Za-z_]\w*/);
    if (!word) return;
    const name = doc.getText(word);
    if (!guides.has(name)) return;
    const reply = await request('textDocument/semanticTokens/full', { textDocument: params.textDocument });
    const data = reply?.data || [];
    let line = 0, character = 0;
    for (let i = 0; i < data.length; i += 5) {
      line += data[i];
      if (line > position.line) break;
      character = data[i] ? data[i + 1] : character + data[i + 1];
      if (line === position.line && data[i + 3] === keyword && character === word.start.character
          && data[i + 2] === name.length) return { name, range: word };
    }
  }

  async function read(name, withLinks = true) {
    if (typeof name !== 'string' || name.length > 128 || !workspace.isTrusted) return;
    if (name.startsWith(guideName)) return guide(name.slice(guideName.length));
    if (!validName(name)) return;
    const data = await request('kscript/docs', { name });
    const entry = nativeEntry(data);
    if (!entry) return guide(name);
    if (withLinks && entry.kind === 'type') {
      const others = await request('kscript/searchDocs', { query: name, limit: 40 });
      entry.related = [...new Set((others || []).map(d => d.name).filter(n =>
        validName(n) && (n.startsWith(name + '.') || n.startsWith(name + '->') || n.startsWith(name + '[]->'))))];
    }
    return entry;
  }

  async function search(view, query) {
    if (typeof query !== 'string' || query.length > 128) return;
    const term = query.trim().toLowerCase();
    searching = !!term;
    ++revision;
    const id = ++searchRevision;
    const results = [];
    if (searching) {
      try {
        const docs = await request('kscript/searchDocs', { query: term, limit: 30 });
        for (const d of docs || []) {
          if (validName(d?.name)) results.push({ name: d.name, title: d.name, kind: nativeKind(d), summary: d.description });
        }
      } catch {
        // The offline guides remain searchable during a server restart.
      }
      for (const [prefix, description] of guides) {
        if ((prefix + ' ' + description).toLowerCase().includes(term)) results.push(guide(prefix));
      }
    }
    if (id !== searchRevision || view !== paneView || !workspace.isTrusted) return;
    await view.webview.postMessage({ type: 'results', query, groups: groupResults(results) });
    if (!searching) followCaret(window.activeTextEditor);
  }

  async function ownAt(location) {
    // Never read a new file based on an LSP reply or a webview message.
    const doc = connection?.documents.get(location?.uri);
    if (!doc) return;
    const version = doc.version;
    const position = location.range.start;
    const hover = await request('textDocument/hover', at(doc, position));
    if (!hover || !current(doc, version)) return;
    const [signature, ...paragraphs] = hover.contents.value.split('\n\n');
    const label = doc.getText(toRange(location.range));
    const entry = ownEntry(signature, paragraphs.join('\n\n'), label);
    const lines = [];
    for (let n = position.line; n < Math.min(doc.lineCount, position.line + PREVIEW_LINES); n++) lines.push(doc.lineAt(n).text);
    entry.location = { doc, version, position };
    entry.where = `${workspace.asRelativePath(doc.uri)}, line ${position.line + 1}`;
    entry.preview = declarationPreview(lines);
    return { key: `own:${location.uri}:${position.line}`, entry };
  }

  async function targetAt(doc, position, selected) {
    if (selected) {
      const { range, text } = selected;
      const found = await request('kscript/docsForSuggestion', {
        textDocument: { uri: doc.uri.toString() }, range: { start: pt(range.start), end: pt(range.end) }, text,
      });
      if (found?.name) return { key: 'builtin:' + found.name, entry: await read(found.name) };
      if (found?.definition) return ownAt(found.definition);
      return suggestion(matchSuggestion(suggestions, text));
    }
    const builtIn = await lookup(doc, position);
    if (builtIn) return { key: 'builtin:' + builtIn.name, entry: await read(builtIn.name) };
    const location = await request('textDocument/definition', at(doc, position));
    return ownAt(Array.isArray(location) ? location[0] : location);
  }

  function drawPane() {
    if (!paneView) return;
    paneView.description = pinned ? 'Pinned' : undefined;
    paneView.webview.html = paneHtml(shown?.entry, pinned ? 'Pinned' : shown?.status || 'Following the caret', pinned);
  }

  function show(target, status) {
    if (!target?.entry || !following()) return;
    if (shown?.key === target.key && shown.entry.signature === target.entry.signature &&
        shown.entry.summary === target.entry.summary && shown.entry.location?.version === target.entry.location?.version) {
      if (shown.status !== status) paneView.webview.postMessage({ type: 'status', status });
      shown.status = status;
      return;
    }
    shown = { ...target, status };
    drawPane();
  }

  // A new caret position, suggestion, pin or search cancels an in-flight follow.
  async function followCaret(editor, selected) {
    clearTimeout(timer);
    const id = ++revision;
    const doc = editor?.document;
    const position = editor?.selection?.active;
    if (!following() || !doc || !position || !current(doc, doc.version)) return;
    const version = doc.version;
    if (selected) lastSuggestion = Date.now();
    try {
      const target = await targetAt(doc, position, selected);
      if (id !== revision || !current(doc, version) || editor !== window.activeTextEditor ||
          !samePosition(position, editor.selection.active)) return;
      show(target, selected ? SUGGESTION : `Following the caret · line ${position.line + 1}`);
    } catch {
      // A stopped server or stale position leaves the current page visible.
    }
  }

  function suggestion(item) {
    if (!item?.detail) return;
    const label = itemLabel(item);
    const documentation = item.documentation?.value ?? item.documentation;
    const builtin = /^(\w+(?:\[\])?(?:\.|->)\w+)(?:\(|:)/.exec(item.detail);
    if (builtin && validName(builtin[1])) {
      const entry = nativeEntry({ name: builtin[1], signature: item.detail, description: documentation });
      return { key: 'builtin:' + entry.name, entry };
    }
    if (item.kind === vscode.CompletionItemKind.Snippet) return { key: 'builtin:' + label, entry: guide(label) };
    return { key: 'item:' + label, entry: ownEntry(item.detail, documentation, label) };
  }

  function pin(value) {
    pinned = value;
    ++revision;
    drawPane();
    if (!pinned) return followCaret(window.activeTextEditor);
  }

  async function showPinned(name) {
    const id = ++revision;
    const entry = await read(name);
    if (id !== revision || !entry || !paneView || !workspace.isTrusted) return;
    shown = { entry, key: 'builtin:' + name, status: 'Following the caret' };
    pin(true);
  }

  async function goToDefinition() {
    const location = shown?.entry.location;
    if (!location) return;
    const { doc, version, position } = location;
    if (!current(doc, version)) return;
    const editor = await window.showTextDocument(doc);
    if (!current(doc, version) || editor.document !== doc) return;
    const p = new vscode.Position(position.line, position.character);
    editor.selection = new vscode.Selection(p, p);
    editor.revealRange(new vscode.Range(p, p), vscode.TextEditorRevealType.InCenterIfOutsideViewport);
  }

  async function message(view, m) {
    if (!workspace.isTrusted || !m || (view !== paneView && view !== panel)) return;
    try {
      if (m.type === 'edit' && typeof m.code === 'string' && m.code.length <= 65536) {
        const doc = await workspace.openTextDocument({ language: 'kscript', content: m.code });
        if (workspace.isTrusted) await window.showTextDocument(doc);
      }
      if (m.type === 'run' && typeof m.code === 'string') {
        const text = await runExample(workspace, executable, m.code);
        if (text !== undefined) await view.webview.postMessage({ type: 'ran', code: m.code, text });
      }
      if (m.type === 'open' && typeof m.name === 'string') await openPage(m.name);
      if (m.type === 'related') await (view === paneView ? showPinned(m.name) : openPage(m.name));
      if (view !== paneView) return;
      if (m.type === 'goto') await goToDefinition();
      if (m.type === 'pin') pin(true);
      if (m.type === 'follow') {
        ++searchRevision;
        searching = false;
        await pin(false);
      }
      if (m.type === 'search') await search(view, m.query);
    } catch (error) {
      window.showErrorMessage(error.message);
    }
  }

  async function openPage(name) {
    const id = ++pageRevision;
    const entry = await read(name);
    if (id !== pageRevision || !workspace.isTrusted) return;
    if (!entry) return window.showInformationMessage('The KScript docs have no matching entry.');
    if (!panel) {
      const view = window.createWebviewPanel('kscript.docsPage', entry.title, vscode.ViewColumn.Active,
        { ...options, retainContextWhenHidden: true });
      panel = view;
      view.iconPath = { light: vscode.Uri.joinPath(context.extensionUri, 'icons', 'docs-light.svg'),
        dark: vscode.Uri.joinPath(context.extensionUri, 'icons', 'docs-dark.svg') };
      view.onDidDispose(() => { panel = undefined; ++pageRevision; });
      view.webview.onDidReceiveMessage(m => message(view, m));
    }
    panel.title = `${entry.title} · KScript Docs`;
    panel.webview.html = pageHtml(entry);
    panel.reveal(undefined, false);
  }

  const pane = {
    resolveWebviewView(view) {
      paneView = view;
      view.webview.options = options;
      view.onDidDispose(() => {
        if (paneView !== view) return;
        ++revision;
        paneView = undefined;
        searching = false;
      });
      view.onDidChangeVisibility(() => { if (view.visible) followCaret(window.activeTextEditor); });
      view.webview.onDidReceiveMessage(m => message(view, m));
      drawPane();
      return followCaret(window.activeTextEditor);
    },
  };

  // A definition just beyond the name gives Cmd/Ctrl-click an underline
  // without continuously marking the source as a link. Only landing there
  // through a command should replace the ordinary hover with the popup.
  async function provideDefinition(doc, position, token) {
    const version = doc.version;
    if (!current(doc, version) || token.isCancellationRequested) return;
    const target = await lookup(doc, position);
    if (!target || !current(doc, version) || token.isCancellationRequested) return;
    const range = toRange(target.range);
    const end = range.end;
    const after = end.character < doc.lineAt(end.line).text.length
      ? end.translate(0, 1) : end.line + 1 < doc.lineCount ? new vscode.Position(end.line + 1, 0) : end;
    jump = { doc, version, range, at: after, name: target.name };
    const landing = new vscode.Range(after, after);
    return [{ originSelectionRange: range, targetUri: doc.uri, targetRange: landing, targetSelectionRange: landing }];
  }

  async function showPopup(name, uri, line, character) {
    const editor = window.visibleTextEditors?.find(e => e.document.uri.toString() === uri) || window.activeTextEditor;
    const doc = editor?.document;
    if (!doc || (uri && doc.uri.toString() !== uri) || !current(doc, doc.version)) return;
    const version = doc.version;
    const initial = editor.selection.active;
    const position = line == null ? initial : new vscode.Position(line, character);
    const target = await lookup(doc, position);
    if (!target || (name && name !== target.name)) return;
    const entry = await read(target.name, false);
    if (!entry || !current(doc, version) || editor !== window.activeTextEditor || !samePosition(initial, editor.selection.active)) return;
    const range = toRange(target.range);
    popup = { doc, version, range, entry };
    editor.selection = new vscode.Selection(range.start, range.start);
    await commands.executeCommand('editor.action.showHover', { focus: 'noAutoFocus' });
  }

  function provideHover(doc, position) {
    if (popup?.doc === doc && current(doc, popup.version) && popup.range.contains(position)) {
      const markdown = new vscode.MarkdownString(popupMarkdown(popup.entry));
      markdown.isTrusted = { enabledCommands: [OPEN_COMMAND] };
      return new vscode.Hover(markdown, popup.range);
    }
  }

  function onSelection(event) {
    const editor = event.textEditor;
    const doc = editor.document;
    const kind = vscode.TextEditorSelectionChangeKind;
    if (jump?.doc === doc && current(doc, jump.version) && event.kind !== kind.Mouse && event.kind !== kind.Keyboard
        && event.selections.length === 1 && event.selections[0].isEmpty && samePosition(event.selections[0].active, jump.at)) {
      const { name, range } = jump;
      jump = undefined;
      return showPopup(name, doc.uri.toString(), range.start.line, range.start.character).catch(() => {});
    }
    jump = undefined;
    if (popup?.doc === doc && !event.selections.some(s => popup.range.contains(s.active))) popup = undefined;
    if (editor !== window.activeTextEditor || !following()) return;
    ++revision;
    clearTimeout(timer);
    timer = setTimeout(() => followCaret(editor), Math.max(FOLLOW_DELAY, lastSuggestion + SUGGESTION_HOLD - Date.now()));
  }

  async function focus() {
    if (!workspace.isTrusted) return;
    await commands.executeCommand(`${PANE_VIEW}.focus`);
    return paneView?.webview.postMessage({ type: 'focus' });
  }

  context.subscriptions.push(
    commands.registerCommand(POPUP_COMMAND, showPopup),
    commands.registerCommand(OPEN_COMMAND, openPage),
    commands.registerCommand('kscript.docs.search', focus),
    commands.registerCommand('kscript.searchDocs', focus),
    commands.registerCommand('kscript.openDocs', name => typeof name === 'string' ? openPage(name) : commands.executeCommand(`${PANE_VIEW}.focus`)),
    commands.registerCommand('kscript.pinDocs', () => pin(!pinned)),
    commands.registerCommand('kscript.docs.paneState', () => ({
      key: shown?.key, status: pinned ? 'Pinned' : shown?.status, visible: !!paneView?.visible,
    })),
    window.registerWebviewViewProvider(PANE_VIEW, pane, { webviewOptions: { retainContextWhenHidden: true } }),
    window.onDidChangeTextEditorSelection(onSelection),
    window.onDidChangeActiveTextEditor(editor => { popup = jump = undefined; followCaret(editor); }),
    { dispose() { clearTimeout(timer); ++revision; ++pageRevision; panel?.dispose(); } },
  );

  // VS Code reports each highlighted item through selectedCompletionInfo.
  // This listener never inserts its own inline suggestions.
  if (vscode.languages.registerInlineCompletionItemProvider) {
    context.subscriptions.push(vscode.languages.registerInlineCompletionItemProvider({ language: 'kscript', scheme: 'file' }, {
      provideInlineCompletionItems(doc, position, context) {
        const editor = window.activeTextEditor;
        if (context.selectedCompletionInfo && editor?.document === doc && following()) {
          followCaret(editor, context.selectedCompletionInfo);
        }
      },
    }));
  }

  registerServers(vscode, context, executable);

  return {
    connect(server, documents, legend) {
      connection = server ? { server, documents, keyword: legend?.tokenTypes?.indexOf('keyword') } : undefined;
      popup = jump = undefined;
      suggestions = [];
      ++pageRevision;
      followCaret(window.activeTextEditor);
    },
    suggest(item) {
      if (following() && item.detail) {
        ++revision;
        clearTimeout(timer);
        lastSuggestion = Date.now();
        show(suggestion(item), SUGGESTION);
      }
      return item;
    },
    remember(items) { suggestions = items; },
    provideHover,
    provideDefinition,
  };
}

/// The MCP server of the CLI, one for each folder. The CLI still checks the
/// selected tools in each project before it serves requests.
function registerServers(vscode, context, executable) {
  const { workspace } = vscode;
  const cursor = typeof vscode.cursor?.mcp?.registerServer === 'function' ? vscode.cursor.mcp : undefined;
  const provider = vscode.lm?.registerMcpServerDefinitionProvider && vscode.McpStdioServerDefinition;
  if (!cursor && !provider) return;
  const files = () => workspace.isTrusted ? (workspace.workspaceFolders || []).filter(f => f.uri.scheme === 'file') : [];
  const changed = new vscode.EventEmitter();
  context.subscriptions.push(changed,
    workspace.onDidChangeWorkspaceFolders(() => changed.fire()),
    workspace.onDidChangeConfiguration(e => { if (e.affectsConfiguration('kscript.server.path')) changed.fire(); }));

  // The CLI takes no link for --dir, but this folder is one the person opened.
  const real = dir => { try { return fs.realpathSync.native(dir); } catch { return dir; } };

  // Cursor reads no provider. It keeps a server until it is taken away, and
  // its servers have no folder of their own, so --dir names it.
  if (cursor) {
    let names = [];
    const remove = () => {
      for (const name of names) {
        try { cursor.unregisterServer?.(name); } catch { /* Cursor is closing. */ }
      }
      names = [];
    };
    const register = () => {
      remove();
      const folders = files();
      let command;
      // Every other command says what is wrong with the setting.
      try { command = executable(); } catch { return; }
      folders.forEach((folder, i) => {
        const name = folders.length === 1 ? 'kscript' : 'kscript-' + (i + 1);
        const args = ['mcp', '--dir', real(folder.uri.fsPath), '--env', 'local'];
        cursor.registerServer({ name, server: { command, args, env: {} } });
        names.push(name);
      });
    };
    context.subscriptions.push(changed.event(register), { dispose: remove });
    register();
    return;
  }

  context.subscriptions.push(vscode.lm.registerMcpServerDefinitionProvider('kscript.docs', {
    onDidChangeMcpServerDefinitions: changed.event,
    provideMcpServerDefinitions() {
      const folders = files();
      return folders.map(folder => {
        const label = folders.length === 1 ? 'KScript Docs' : 'KScript Docs (' + folder.uri.fsPath + ')';
        const definition = new vscode.McpStdioServerDefinition(label, executable(), ['mcp', '--env', 'local']);
        definition.cwd = folder.uri;
        return definition;
      });
    },
  }));
}

module.exports = { registerServers, registerDocs };
