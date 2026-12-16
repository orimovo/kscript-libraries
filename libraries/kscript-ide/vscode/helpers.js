// The language and CLI own the templates. This adapter owns editor choices,
// insert ranges and file navigation. It never loads or runs project code.
'use strict';
const vscode = require('vscode');
const { window, workspace } = vscode;
const path = require('node:path');
const fs = require('node:fs/promises');
const { projectFolder, generate, openGenerated } = require('./make');
const snippets = Object.values(require('./snippets.json'));
const testSnippets = Object.values(require('./tests.json'));
const byPrefix = new Map(snippets.map(item => [item.prefix, item]));
const identifier = /^[a-zA-Z_][a-zA-Z_0-9]*$/;
const safeModule = /^(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.kscript$/;
const defaults = body => body.join('\n').replace(/\$\{\d+:([^}]*)\}/g, '$1');

// Project edits and links must stay in the selected folder, even when a
// search provider follows links. A nested package owns its own formatting.
async function sourceIn(folder, file, hasManifest) {
  let dir = folder.uri.fsPath;
  if (path.resolve(file) !== file) return false;
  const relative = path.relative(dir, file);
  if (path.isAbsolute(relative) || !relative.endsWith('.kscript')) return false;
  const parts = relative.split(path.sep);
  if (parts[0] === '..') return false;
  for (const name of parts.slice(0, -1)) {
    dir = path.join(dir, name);
    if (!(await fs.lstat(dir)).isDirectory()) return false;
    if (hasManifest && await hasManifest(dir)) return false;
  }
  return (await fs.lstat(file)).isFile();
}

function example(prefix) {
  const item = byPrefix.get(prefix);
  return item && defaults(item.body);
}

function current(doc, version) {
  return workspace.isTrusted && !doc.isClosed && doc.version === version;
}

// Only at statement boundaries. Let the native server handle receivers,
// argument lists, strings and existing names. Do not scan entire large files.
function statements(doc, at) {
  const line = doc.getText(new vscode.Range(new vscode.Position(at.line, 0), at));
  const match = /^\s*([a-z]+)$/.exec(line);
  if (!match || !vscode.SnippetString) return [];
  const word = match[1];
  const src = doc.getText();
  if (src.length > 262144) return [];
  const before = src.slice(0, doc.offsetAt ? doc.offsetAt(at) : src.split('\n').slice(0, at.line).join('\n').length + at.character + (at.line ? 1 : 0));
  const code = before.replace(/\/\/[^\n]*|\/\*[\s\S]*?\*\/|`{3}[\s\S]*?`{3}|"(?:\\.|[^"\\\n])*"|'[^'\n]*'/g, '');
  if (/\/\*|`{3}/.test(code)) return [];
  const nested = code.split('{').length > code.split('}').length;
  const found = [];
  const test = doc.uri.scheme === 'file' && doc.uri.fsPath.endsWith('.test.kscript');
  for (const item of test ? snippets.concat(testSnippets) : snippets) {
    if (!item.prefix.startsWith(word)) continue;
    if (nested && ['main', 'fn', 'export', 'import', 'lib', 'type', 'interface', 'enum', 'test'].includes(item.prefix)) continue;
    const suggestion = new vscode.CompletionItem(item.prefix, vscode.CompletionItemKind.Snippet);
    suggestion.detail = item.description;
    suggestion.documentation = defaults(item.body);
    suggestion.range = new vscode.Range(new vscode.Position(at.line, at.character - word.length), at);
    suggestion.sortText = '0' + item.prefix;
    suggestion.insertText = new vscode.SnippetString(item.body.join('\n'));
    found.push(suggestion);
  }
  return found;
}

function registerHelpers(context, invoke) {
  async function addImport() {
    const editor = window.activeTextEditor;
    const doc = editor?.document;
    if (!workspace.isTrusted || doc?.languageId !== 'kscript' || doc.uri.scheme !== 'file') return;
    const folder = workspace.getWorkspaceFolder(doc.uri);
    if (!folder) return window.showInformationMessage('Open a project folder to add imports.');
    const version = doc.version;
    const source = doc.getText();
    const used = new Set([...source.matchAll(/^\s*import\s+["']([^"']+)["']/gm)].map(m => m[1]));
    const targets = [];
    const files = await workspace.findFiles('**/*.kscript', '**/{.git,.kscript,node_modules,target,vendor}/**', 256);
    for (const file of files) {
      if (file.scheme !== 'file' || file.fsPath === doc.uri.fsPath || file.fsPath.endsWith('.test.kscript')) continue;
      const rel = path.relative(path.dirname(doc.uri.fsPath), file.fsPath).split(path.sep).join('/');
      if (safeModule.test(rel) && !used.has(rel) && await sourceIn(folder, file.fsPath).catch(() => false)) targets.push('./' + rel);
    }
    const root = folder.uri.fsPath;
    if (!current(doc, version)) return;
    const list = await invoke(['lib', 'list'], root);
    for (const item of list.libraries) {
      if (item.status === 'selected' && item.path && /^[\w-]+\/[\w-]+$/.test(item.package)) targets.push(item.package);
    }
    const items = [...new Set(targets)].sort().filter(name => !used.has(name)).map(name => ({ label: name }));
    if (!items.length) return window.showInformationMessage('No more local modules or selected libraries to import.');
    const choice = await window.showQuickPick(items, { title: 'Import a module or library' });
    if (!choice || !current(doc, version)) return;
    const suggest = path.basename(choice.label, '.kscript').replace(/-([a-z])/g, (_, c) => c.toUpperCase()).replace(/-/g, '_');
    const validateInput = name => !identifier.test(name) || /^(?:as|let|var|fn|type|import|export|const|if|else|for|enum|in|return|true|false|null|while|interface)$/.test(name) ||
      new RegExp('\\b(?:as|let|var|const|fn|type|interface|enum)\\s+' + name + '\\b').test(source)
      ? 'Choose an unused identifier.' : undefined;
    const alias = await window.showInputBox({ title: 'Import alias', value: suggest, validateInput });
    if (!alias || validateInput(alias) || !current(doc, version) || window.activeTextEditor !== editor) return;
    const statement = byPrefix.get('import').body[0].replace(/\$\{1:[^}]*\}/, choice.label).replace(/\$\{2:[^}]*\}/, alias);
    await editor.edit(edit => edit.insert(new vscode.Position(0, 0), statement + (doc.eol === 2 ? '\r\n' : '\n')));
  }

  // Port of the original Make picker. Query the selected executable rather
  // than keeping a second registry of generators in the extension.
  async function make() {
    const root = projectFolder();
    if (!root) return window.showInformationMessage('Open a local project folder first.');
    const { templates } = await invoke(['make', '--list'], root);
    const chosen = await window.showQuickPick(templates.map(t => ({ label: t.type, description: t.description })), { title: 'KScript Make' });
    if (!chosen || !workspace.isTrusted) return;
    const name = await window.showInputBox({ prompt: 'Name for ' + chosen.label, validateInput: value =>
      /^[A-Za-z][A-Za-z0-9]*$/.test(value) ? undefined : 'Use a name such as BlogPost.' });
    if (!name || !workspace.isTrusted) return;
    const files = await generate(invoke, root, chosen.label, name);
    await openGenerated(root, files[0]);
  }
  for (const [name, action] of [['kscript.import', addImport], ['kscript.make', make]]) {
    context.subscriptions.push(vscode.commands.registerCommand(name, async () => {
      try { await action(); } catch (err) { window.showErrorMessage(err.message); }
    }));
  }
}

module.exports = { registerHelpers, statements, example, snippets, sourceIn };
