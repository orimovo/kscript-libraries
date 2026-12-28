// Minimal VS Code surface for testing the packaged extension with a real CLI.
// The optional host test also exercises VS Code's own task and provider APIs.
'use strict';
const assert = require('node:assert/strict');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL, fileURLToPath } = require('node:url');
const [root, cli] = process.argv.slice(2);
const rich = process.env.KSCRIPT_TEST_EDITOR === 'yes';
const dir = path.join(root, 'extension');
const manifest = require(path.join(dir, 'package.json'));
assert.equal(manifest.capabilities.untrustedWorkspaces.supported, false);
for (const key of ['path', 'extraArgs', 'trace']) {
  assert.equal(manifest.contributes.configuration.properties['kscript.server.' + key].scope, 'machine');
}
const { extraArguments } = require(path.join(dir, 'lsp.js'));
assert.deepEqual(extraArguments(['--x', 1]), ['--x']);
assert.deepEqual(extraArguments(undefined), []);
assert.throws(() => extraArguments(['--workspace', '/']), /cannot name folders/);
assert.deepEqual(manifest.contributes.languages.map(l => l.extensions), [['.kscript'], ['.ks.css'], ['.ks.scss']]);
assert.equal(manifest.contributes.keybindings[0].key, 'ctrl+f5');
// A project must not turn on what a person turned off.
assert.equal(manifest.contributes.configuration.properties['kscript.project.auto'].scope, 'application');
// Lines copied from `kscript check` in a terminal.
const [list, single] = manifest.contributes.problemMatchers;
const line = new RegExp(list.pattern.regexp).exec('main.kscript:5:18     KS_NAME  Unknown name nope');
assert.deepEqual(line.slice(1), ['main.kscript', '5', '18', 'KS_NAME', 'Unknown name nope']);
assert(!new RegExp(list.pattern.regexp).test('2 mistakes in 2 files'));
assert.match('error[KS_NAME]: Unknown name', new RegExp(single.pattern[0].regexp));
assert.deepEqual(new RegExp(single.pattern[1].regexp).exec('  --> one.kscript:1:6').slice(1), ['one.kscript', '1', '6']);
const file = path.join(root, 'file with spaces.kscript');
const doc = {
  version: 1, languageId: 'kscript', text: 'let who: email = "Joan@Example.COM"\r\necho "🧭"; echo who.doman',
  uri: { scheme: 'file', fsPath: file, toString: () => pathToFileURL(file).href },
  getText(range) {
    if (!range) return this.text;
    const start = range.start;
    assert.equal(start.line, range.end.line);
    return this.text.split('\n')[start.line].slice(start.character, range.end.character);
  },
  lineAt(n) { return { text: this.text.split('\n')[n] }; },
  positionAt(n) {
    const lines = this.text.slice(0, n).split('\n');
    return new Position(lines.length - 1, lines.at(-1).length);
  },
};
class Position { constructor(line, character) { Object.assign(this, { line, character }); } }
class Range { constructor(start, end) { Object.assign(this, { start, end }); } }
class Program { constructor(command, args, options) { Object.assign(this, { command, args, options }); } }

let configured = cli;
let auto;
const errors = [];
// What a person is asked before the debugger gives rights, and the answer.
const questions = [];
let answer;
const stored = new Map();
const registered = {};
const disposable = { dispose() {} };
const noop = () => disposable;
const capture = key => (_type, provider) => {
  registered[key] = provider;
  return { dispose() { delete registered[key]; } };
};
const tests = new Map();
const results = [];
const token = { onCancellationRequested: noop };
const controller = {
  createRunProfile(_title, _kind, cb) { registered.test = cb; },
  createTestItem(id, label, uri) {
    const children = new Map();
    children.replace = items => { children.clear(); items.forEach(item => children.set(item.id, item)); };
    return { id, label, uri, children };
  },
  items: Object.assign(tests, {
    add(item) { tests.set(item.id, item); },
    replace(items) { tests.clear(); items.forEach(item => this.add(item)); },
  }),
  createTestRun() {
    return {
      token, started: noop, end: noop,
      passed: item => results.push(['passed', item.label]),
      errored: (_, error) => results.push(['errored', error.message]),
      skipped: item => results.push(['skipped', item.label]),
      failed: (_, errors) => results.push(['failed', errors.map(e => e.message)]),
      appendOutput: line => results.push(['output', line]),
    };
  },
};
const status = { show: noop, hide: noop };
const fileUri = file => ({ scheme: 'file', fsPath: file, toString: () => pathToFileURL(file).href });
const suite = fileUri(path.join(root, 'sample.test.kscript'));
const watching = new Map();
const published = new Map();
const workspace = {
  isTrusted: false, textDocuments: [doc],
  fs: { readFile: async uri => fs.readFileSync(uri.fsPath) },
  getConfiguration: () => ({ get: key => key === 'project.auto' ? auto : configured }),
  getWorkspaceFolder: () => ({ uri: fileUri(root) }),
  asRelativePath: uri => path.basename(uri.fsPath),
  findFiles: async () => [suite],
  // Only the watchers that the language server asked for name a folder.
  createFileSystemWatcher(pattern) {
    const on = kind => cb => { if (pattern.base) watching.set(pattern.base.uri.fsPath + kind + pattern.pattern, cb); return disposable; };
    return { onDidCreate: on('+'), onDidChange: on('~'), onDidDelete: on('-'), dispose: noop };
  },
  onWillRenameFiles(cb) { registered.files = cb; return disposable; },
  onDidChangeWorkspaceFolders(cb) { registered.folders = cb; return disposable; }, workspaceFolders: [{ uri: fileUri(root) }],
  onDidChangeConfiguration: noop, onDidOpenTextDocument: noop, onDidCloseTextDocument: noop,
  registerTextDocumentContentProvider: noop,
  onDidChangeTextDocument(cb) { registered.change = cb; return disposable; },
};
const api = {
  workspace, Position, Range, RelativePattern: class { constructor(base, pattern) { Object.assign(this, { base, pattern }); } }, DebugAdapterExecutable: Program, ProcessExecution: Program,
  window: {
    activeTextEditor: { document: doc }, showErrorMessage: message => errors.push(message),
    showInformationMessage: noop,
    showWarningMessage: async (message, { modal, detail }, ...choices) => {
      assert(modal);
      questions.push({ message, lines: detail.split('\n').slice(2), choices });
      return choices.includes(answer) ? answer : undefined;
    },
    registerWebviewViewProvider: (id, provider) => capture(id === 'kscript.makePane' ? 'makePane' : 'view')(id, provider), onDidChangeTextEditorSelection: cb => { registered.selection = cb; return disposable; },
    createStatusBarItem: () => status, onDidChangeActiveTextEditor: noop,
    createOutputChannel: () => ({ show: noop, info: noop, warn: noop, error: noop }),
  },
  lm: { registerMcpServerDefinitionProvider: capture('mcp') },
  McpStdioServerDefinition: class { constructor(label, command, args) { Object.assign(this, { label, command, args }); } },
  Uri: { file: fileUri, parse: value => fileUri(fileURLToPath(value)), joinPath: (uri, name) => fileUri(path.join(uri.fsPath, name)) },
  SymbolInformation: class { constructor(name, kind, container, location) { Object.assign(this, { name, kind, container, location }); } },
  SemanticTokens: class { constructor(data) { this.data = data; } }, SemanticTokensLegend: class {},
  CodeAction: class { constructor(title, kind) { Object.assign(this, { title, kind }); } },
  CodeActionKind: { QuickFix: 'quickfix', RefactorRewrite: 'refactor.rewrite' },
  DocumentLink: class { constructor(range, target) { Object.assign(this, { range, target }); } },
  EventEmitter: class { event = noop; fire() {} },
  TestMessage: class { constructor(message) { this.message = message; } },
  TestRunRequest: class { constructor(include) { this.include = include; } },
  TestRunProfileKind: { Run: 1 }, StatusBarAlignment: { Right: 2 },
  tests: { createTestController: () => controller },
  CompletionItemKind: { Property: 9, Field: 4, Snippet: 14 },
  SnippetString: class { constructor(value) { this.value = value; } },
  MarkdownString: class { constructor(value=''){this.value=value;} appendText(value) { this.value = value; return this; } },
  Hover: class { constructor(contents, range) { Object.assign(this, { contents, range }); } },
  Location: class { constructor(uri, range) { Object.assign(this, { uri, range }); } },
  DocumentSymbol: class { constructor(name, detail, kind, range, selectionRange) {
    Object.assign(this, { name, detail, kind, range, selectionRange });
  } },
  CodeLens: class { constructor(range, command) { Object.assign(this, { range, command }); } },
  SignatureHelp: class {},
  SignatureInformation: class { constructor(label) { this.label = label; } },
  ParameterInformation: class { constructor(label) { this.label = label; } },
  DocumentHighlight: class { constructor(range, kind) { Object.assign(this, { range, kind }); } },
  FoldingRange: class { constructor(start, end) { Object.assign(this, { start, end }); } },
  InlayHint: class { constructor(position, label, kind) { Object.assign(this, { position, label, kind }); } },
  WorkspaceEdit: class {
    edits = [];
    replace(uri, range, text) { this.edits.push({ uri, range, text }); }
  },
  commands: { registerCommand: (name, cb) => { registered[name] = cb; } },
  debug: { registerDebugConfigurationProvider: capture('launch'), registerDebugAdapterDescriptorFactory: capture('adapter') },
  languages: {
    match: () => true, registerCompletionItemProvider: capture('completion'), registerInlineCompletionItemProvider: capture('inline'),
    registerHoverProvider: capture('hover'), registerDefinitionProvider: capture('definition'),
    registerTypeDefinitionProvider: capture('typeDefinition'), registerReferenceProvider: capture('references'),
    registerSignatureHelpProvider: capture('signatures'), registerDocumentSymbolProvider: capture('symbols'),
    registerDocumentHighlightProvider: capture('highlights'), registerFoldingRangeProvider: capture('folding'),
    registerInlayHintsProvider: capture('hints'), registerRenameProvider: capture('rename'),
    registerCodeLensProvider: (...args) => capture(registered.lenses ? 'refLenses' : 'lenses')(...args),
    registerWorkspaceSymbolProvider(provider) { registered.workspace = provider; return disposable; },
    registerDocumentLinkProvider: capture('links'), registerDocumentSemanticTokensProvider: capture('tokens'),
    registerCodeActionsProvider: capture('actions'),
    registerDocumentFormattingEditProvider: capture('format'),
    createDiagnosticCollection: () => ({
      set(uri, items) {
        published.set(uri.fsPath, items);
        if (uri.fsPath === file) registered.issues = items;
      },
      delete(uri) { published.delete(uri.fsPath); }, clear() { published.clear(); },
    }),
  },
  Diagnostic: class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } }, DiagnosticSeverity: { Error: 0 },
  CompletionItem: class { constructor(label, kind) { Object.assign(this, { label, kind }); } },
  CompletionList: class { constructor(items) { this.items = items; } },
  TextEdit: { replace: (range, newText) => ({ range, newText }) },
  Task: class { constructor(_def, _scope, _name, _source, execution) { this.execution = execution; } },
  TaskRevealKind: { Always: 1 },
  tasks: {
    async executeTask({ execution: { command, args, options } }) {
      assert.equal(command, cli);
      assert.deepEqual(args, [file, '--env', 'dev']);
      assert.equal((await execFile(command, args, options)).stdout.trim(), 'ok');
      registered.ran = true;
    },
  },
};
// Resolve the editor API only in the temporary copy. No node_modules are shipped.
fs.mkdirSync(path.join(dir, 'node_modules', 'vscode'), { recursive: true });
fs.writeFileSync(path.join(dir, 'node_modules', 'vscode', 'index.js'), 'module.exports = global.testEditor;');
global.testEditor = api;
// Desktop FlowIDE wraps execFile without Node's promisify.custom symbol.
const child = require('node:child_process');
const originalExecFile = child.execFile;
child.execFile = (...args) => originalExecFile(...args);
const extension = require(path.join(dir, 'extension.js'));
child.execFile = originalExecFile;

const { checkable, plain } = require(path.join(dir, 'stylesheet.js'));
const sheet = (languageId, scheme) => checkable({ languageId, uri: { scheme } });
assert(sheet('kscript-css', 'file') && sheet('kscript-scss', 'untitled'));
assert(!sheet('css', 'file') && !sheet('kscript', 'file') && !sheet('kscript-css', 'kscript-style'));
assert.equal(plain('a { color: {$brand}; }'), 'a { color: xxxxxxxx; }');
const { taskArguments } = require(path.join(dir, 'commands.js'));
assert.deepEqual(taskArguments({ command: 'check' }), ['check', '.', '--env', 'dev']);
assert.equal(taskArguments({ command: 'run', file: '--write' }), undefined);
assert.equal(taskArguments({ command: 'update' }), undefined);

async function waitFor(find, what) {
  for (let n = 0; n < 200; ++n) {
    if (find()) return;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  assert.fail('Timed out waiting for ' + what + ': ' + JSON.stringify([...published]));
}

// A trusted folder is read without a question. Every file has its own
// problems, and the server follows what changes on disk.
async function trustedFolder(change) {
  const initial = doc.text;
  const lib = path.join(root, 'reached.kscript');
  const later = path.join(root, 'later.kscript');
  const codes = name => (published.get(name) || []).map(i => i.code);
  const event = (kind, name) => watching.get(root + kind + '**/*.kscript')(fileUri(name));
  fs.writeFileSync(lib, 'export fn one(): int => missing\n');
  auto = undefined;
  await registered['kscript.restartServer']();
  assert.deepEqual(errors, []);
  if (!watching.size) {
    // A CLI from before it followed changes. The rest of this file covers it.
    assert.match(status.text, /check/);
    fs.unlinkSync(lib);
    auto = false;
    await registered['kscript.restartServer']();
    console.log('KScript trusted folder checks need a newer CLI');
    return;
  }
  assert(watching.has(root + '+**/kscript.json'));
  change('import "./reached.kscript" as lib\nlet a: int = "x"\necho lib.one() + totl');
  await waitFor(() => codes(lib).length, 'the problems of a closed file');
  assert.deepEqual(codes(lib), ['KS_NAME']);
  assert.deepEqual(codes(file), ['KS_TYPE', 'KS_NAME']);
  assert.deepEqual(registered.issues.map(i => i.severity), [0, 0]);
  fs.writeFileSync(lib, 'export fn one(): int => 1\n');
  event('~', lib);
  await waitFor(() => !codes(lib).length, 'the corrected file');
  change('import "./later.kscript" as lib\necho lib.two()');
  await waitFor(() => codes(file).length === 1, 'the missing file');
  fs.writeFileSync(later, 'export fn two(): int => 2\n');
  event('+', later);
  await waitFor(() => !codes(file).length, 'the new file');
  const [target] = await registered.definition.provideDefinition(doc, new Position(1, 11), token);
  assert.equal(target.uri.fsPath, later);
  // The setting of the person turns it off. The import is then no mistake.
  auto = false;
  watching.clear();
  await registered['kscript.restartServer']();
  await waitFor(() => codes(file).length === 1, 'the closed file');
  assert.deepEqual(registered.issues.map(i => [i.code, i.severity]), [['KS_IMPORT', 2]]);
  assert.equal(watching.size, 0);
  // A folder that the CLI does not take leaves the open files checked.
  if (process.platform !== 'win32') {
    const older = path.join(root, 'older');
    fs.writeFileSync(older, '#!/bin/sh\ncase "$*" in *--workspace*) exit 2;; esac\nexec "' + cli + '" "$@"\n', { mode: 0o755 });
    configured = older;
    auto = true;
    published.clear();
    await registered['kscript.restartServer']();
    assert.deepEqual(errors, []);
    assert.match(status.text, /check/);
    await waitFor(() => codes(file).length === 1, 'the open file');
    configured = cli;
    auto = false;
    await registered['kscript.restartServer']();
    fs.unlinkSync(older);
  }
  fs.unlinkSync(lib);
  fs.unlinkSync(later);
  change(initial);
  console.log('KScript trusted folder checks passed');
}

async function languageFeatures(change) {
  change('type Count with [int] { min: 0 }\n/// Doubles a count.\nfn double(value: Count): int {\n    return value * 2\n}\nlet count: Count = 3\nlet result = double(count)\necho result');
  const at = new Position(6, 15);
  const [target] = await registered.definition.provideDefinition(doc, at, token);
  assert.deepEqual(target.range.start, new Position(2, 3));
  const [type] = await registered.typeDefinition.provideTypeDefinition(doc, new Position(6, 22), token);
  assert.deepEqual(type.range.start, new Position(0, 5));
  const hover = await registered.hover.provideHover(doc, at, token);
  assert.match(hover.contents.value, /Doubles a count/);
  assert.equal((await registered.references.provideReferences(doc, at, { includeDeclaration: false }, token)).length, 1);
  assert.equal((await registered.references.provideReferences(doc, at, { includeDeclaration: true }, token)).length, 2);
  assert.equal((await registered.highlights.provideDocumentHighlights(doc, at, token)).length, 2);
  const help = await registered.signatures.provideSignatureHelp(doc, new Position(6, 20), token);
  assert.match(help.signatures[0].label, /double/);
  assert.equal(help.signatures[0].parameters.length, 1);
  const outline = await registered.symbols.provideDocumentSymbols(doc, token);
  assert(outline.some(s => s.kind === 11 && s.name === 'double'));
  assert((await registered.folding.provideFoldingRanges(doc, {}, token)).some(f => f.start === 2 && f.end === 4));
  const hints = await registered.hints.provideInlayHints(doc, new Range(new Position(0, 0), new Position(7, 11)), token);
  assert(hints.some(h => h.label === 'value:' && h.kind === 2));
  const rename = await registered.rename.prepareRename(doc, at, token);
  assert.equal(rename.placeholder, 'double');
  const { edits } = await registered.rename.provideRenameEdits(doc, at, 'twice', token);
  assert.deepEqual(edits.map(e => [e.range.start.line, e.text]), [[2, 'twice'], [6, 'twice']]);
  await assert.rejects(registered.rename.provideRenameEdits(doc, at, 'bad name', token));
  const semantic = await registered.tokens.provideDocumentSemanticTokens(doc, token);
  assert(semantic.data.length > 0 && semantic.data.length % 5 === 0);
  const [symbol] = await registered.workspace.provideWorkspaceSymbols('doubl', token);
  assert.equal(symbol.name, 'double');
  assert.equal(symbol.location.uri, doc.uri);
  const lenses = await registered.refLenses.provideCodeLenses(doc, token);
  assert(lenses.some(l => l.command.title === '1 reference' && l.command.command === 'editor.action.showReferences'));

  await require('./idepages')({ api, registered, doc, at, change, token });
  change('import "./module.kscript" as m\necho m.value');
  const [link] = await registered.links.provideDocumentLinks(doc, token);
  assert.equal(link.target.fsPath, path.join(root, 'module.kscript'));
  fs.mkdirSync(link.target.fsPath);
  assert.deepEqual(await registered.links.provideDocumentLinks(doc, token), []);
  fs.rmdirSync(link.target.fsPath);
  if (process.platform !== 'win32') {
    fs.symlinkSync(doc.uri.fsPath, link.target.fsPath);
    assert.deepEqual(await registered.links.provideDocumentLinks(doc, token), []);
    fs.unlinkSync(link.target.fsPath);
  }
  let result;
  const renameFile = name => registered.files({
    files: [{ oldUri: link.target, newUri: fileUri(path.join(root, name)) }],
    waitUntil(reply) { result = reply; },
  });
  renameFile('../moved.kscript');
  assert.equal(result, undefined);
  renameFile('changed.kscript');
  const [changePath] = (await result).edits;
  assert.equal(changePath.text, './changed.kscript');
  assert.equal(doc.getText(changePath.range), './module.kscript');
  renameFile('stale.kscript');
  change('import "../outside.kscript" as m\necho m.value');
  assert.equal(await result, undefined);
  assert.deepEqual(await registered.links.provideDocumentLinks(doc, token), []);
  change('let n = 1\nn = 2');
  const span = new Range(new Position(1, 0), new Position(1, 1));
  const [fix] = await registered.actions.provideCodeActions(doc, span, { diagnostics: [] }, token);
  assert.equal(fix.kind, 'quickfix');
  assert.equal(fix.edit.edits[0].text, 'var');
  change('var n = 1\necho n');
  const [refactor] = await registered.actions.provideCodeActions(doc, new Range(new Position(0, 4), new Position(0, 5)), { diagnostics: [] }, token);
  assert.equal(refactor.kind, 'refactor.rewrite');
  assert.equal(refactor.edit.edits[0].text, 'let');
  console.log('KScript 0.2.0 provider checks passed');
}

async function projectNavigation(change) {
  const initial = fs.readFileSync(file);
  const select = registered['kscript.selectProject'];
  const find = () => registered.workspace.provideWorkspaceSymbols('unitPrice', token);
  const original = workspace.workspaceFolders;
  const unrelated = path.join(root, 'not selected');
  fs.mkdirSync(unrelated);
  fs.writeFileSync(path.join(unrelated, 'outside.kscript'), 'export fn unitPriceOutside(): int => 1');
  workspace.workspaceFolders = [{ uri: fileUri(unrelated) }, ...original];
  const lib = path.join(root, 'lib', 'quotes.kscript');
  const importer = path.join(root, 'quote.kscript');
  const { schema, router, policy, imports: blockImports, blocks } = require('./blocks');
  fs.writeFileSync(path.join(root, 'schema.kscript'), schema);
  fs.writeFileSync(path.join(root, 'router.kscript'), router);
  fs.writeFileSync(path.join(root, 'policy.kscript'), policy);
  fs.mkdirSync(path.dirname(lib));
  const source = "import './lib/quotes.kscript' as costs\necho costs.unitPrice()";
  const declaration = 'export fn unitPrice(): int => 25';
  fs.writeFileSync(lib, declaration);
  fs.writeFileSync(file, source);
  fs.writeFileSync(importer, source.replaceAll('costs', 'cart'));
  const at = new Position(2, 14);
  change('// Unsaved\n' + source);
  assert.deepEqual(await find(), []);
  api.window.showQuickPick = items => { workspace.isTrusted = false; return items[1]; };
  await select();
  workspace.isTrusted = true;
  assert.deepEqual(await find(), []);
  api.window.showQuickPick = items => items[1];
  await select();
  assert.match(status.text, /check/, errors.join('\n'));
  const symbols = await find();
  assert.deepEqual(symbols.map(s => s.location.uri.fsPath), [lib]);
  const [definition] = await registered.definition.provideDefinition(doc, at, token);
  assert.equal(definition.uri.fsPath, lib);
  assert.deepEqual(definition.range.start, new Position(0, 10));
  const [link] = await registered.links.provideDocumentLinks(doc, token);
  assert.equal(link.target.fsPath, lib);
  const refs = await registered.references.provideReferences(doc, at, {includeDeclaration:true}, token);
  assert.deepEqual(refs.map(r => r.uri.fsPath).sort(), [lib, file, importer].sort());
  assert.equal((await registered.rename.prepareRename(doc, at, token)).placeholder, 'unitPrice');
  const rename = () => registered.rename.provideRenameEdits(doc, at, 'totalPrice', token);
  const edits = (await rename()).edits;
  assert.deepEqual(edits.map(e => e.uri.fsPath).sort(), [lib, file, importer].sort());
  assert(edits.every(e => e.text === 'totalPrice'));
  assert.equal(edits.find(e => e.uri.fsPath === file).range.start.line, 2);
  assert.equal(fs.readFileSync(lib, 'utf8'), declaration);
  let fileChanges;
  registered.files({
    files: [{ oldUri: fileUri(lib), newUri: fileUri(path.join(root, 'lib', 'costs.kscript')) }],
    waitUntil(reply) { fileChanges = reply; },
  });
  const imports = (await fileChanges).edits;
  assert.deepEqual(imports.map(e => e.uri.fsPath).sort(), [file, importer].sort());
  assert(imports.every(e => e.text === './lib/costs.kscript'));
  const stale = rename();
  change('// New overlay\n' + source);
  assert.equal(await stale, undefined);
  fs.writeFileSync(lib, declaration.replace('25', '26'));
  await assert.rejects(rename());
  fs.writeFileSync(lib, declaration);
  const alias = path.join(unrelated, 'late-alias.kscript');
  fs.linkSync(lib, alias);
  assert.deepEqual(await find(), []);
  assert.deepEqual(await registered.links.provideDocumentLinks(doc, token), []);
  fs.unlinkSync(alias);
  // Create a hard link after the server computed a valid multi-file edit.
  // The editor must reject the entire preview, even for identical bytes.
  const lstat = fs.promises.lstat;
  try {
    fs.promises.lstat = async (name, ...args) => {
      if (name === importer && !fs.existsSync(alias)) fs.linkSync(importer, alias);
      return lstat(name, ...args);
    };
    assert.equal(await rename(), undefined);
    assert(fs.existsSync(alias));
  } finally {
    fs.promises.lstat = lstat;
    if (fs.existsSync(alias)) fs.unlinkSync(alias);
  }
  assert.equal((await rename()).edits.length, 3);
  if (process.platform !== 'win32') {
    fs.renameSync(lib, lib + '.saved');
    fs.symlinkSync(path.join(unrelated, 'outside.kscript'), lib);
    assert.deepEqual(await find(), []);
    assert.deepEqual(await registered.links.provideDocumentLinks(doc, token), []);
    await assert.rejects(rename());
    fs.unlinkSync(lib);
    fs.renameSync(lib + '.saved', lib);
  }
  fs.writeFileSync(file, blockImports);
  change(blockImports);
  await select();
  await blocks(doc, change, at => registered.completion.provideCompletionItems(doc, at, token));
  workspace.workspaceFolders = [{uri:fileUri(unrelated)}];
  await registered.folders();
  assert.deepEqual(await find(), []);
  workspace.workspaceFolders = original;
  fs.writeFileSync(file, initial);
  console.log('KScript trusted project provider checks passed');
}

/// Cursor has a call of its own, and gets one server for each folder.
function cursorServers() {
  const { registerServers } = require(path.join(dir, 'docs'));
  const servers = new Map();
  const subscriptions = [];
  let folders, settings, command = cli;
  const cursor = {
    registerServer({ name, server }) { assert(!servers.has(name)); servers.set(name, server); },
    unregisterServer(name) { assert(servers.delete(name)); },
  };
  const fake = {
    cursor: { mcp: cursor },
    lm: { registerMcpServerDefinitionProvider() { assert.fail('Cursor gets each server once'); } },
    McpStdioServerDefinition: class {},
    EventEmitter: class {
      event = cb => { this.cb = cb; return disposable; };
      fire() { this.cb?.(); }
      dispose() {}
    },
    workspace: {
      isTrusted: false, workspaceFolders: [{ uri: fileUri(root) }],
      onDidChangeWorkspaceFolders(cb) { folders = cb; return disposable; },
      onDidChangeConfiguration(cb) { settings = () => cb({ affectsConfiguration: () => true }); return disposable; },
    },
  };
  const start = () => registerServers(fake, { subscriptions }, () => {
    if (!command) throw new Error('No CLI');
    return command;
  });
  start();
  assert.equal(servers.size, 0);
  fake.workspace.isTrusted = true;
  folders();
  const real = fs.realpathSync.native(root);
  assert.deepEqual([...servers], [['kscript', { command: cli, args: ['mcp', '--dir', real, '--env', 'local'], env: {} }]]);
  const other = path.join(root, 'other');
  fake.workspace.workspaceFolders = [{ uri: fileUri(root) }, { uri: fileUri(other) }, { uri: { scheme: 'vscode-remote', fsPath: '/x' } }];
  folders();
  assert.deepEqual([...servers.values()].map(s => s.args[2]), [real, other]);
  // A folder opened through a link: the CLI would refuse the link itself.
  if (process.platform !== 'win32') {
    const link = path.join(root, 'opened-link');
    fs.symlinkSync(root, link);
    fake.workspace.workspaceFolders = [{ uri: fileUri(link) }];
    folders();
    assert.deepEqual([...servers.values()].map(s => s.args[2]), [real]);
    fs.unlinkSync(link);
  }
  command = '';
  settings();
  assert.equal(servers.size, 0);
  command = cli;
  settings();
  fake.workspace.workspaceFolders = undefined;
  folders();
  assert.equal(servers.size, 0);
  fake.workspace.workspaceFolders = [{ uri: fileUri(root) }];
  folders();
  subscriptions.forEach(s => s.dispose());
  assert.equal(servers.size, 0);
  // Neither editor call: nothing happens.
  delete fake.lm;
  fake.cursor = {};
  subscriptions.length = 0;
  start();
  assert.equal(subscriptions.length, 0);
}

async function exercise() {
  cursorServers();
  const context = { extensionUri: fileUri(dir), extension: { packageJSON: manifest }, subscriptions: [],
    globalState: { get: (key, other) => stored.get(key) ?? other, update: async (key, value) => { stored.set(key, value); } } };
  await extension.activate(context);
  assert.deepEqual(registered, {});
  workspace.isTrusted = true;
  await extension.activate(context);
  assert.deepEqual(errors, []);
  assert.match(status.text, /check/);
  assert.deepEqual(registered.lenses.provideCodeLenses(doc).map(l => l.command.command), ['kscript.run', 'kscript.debug']);
  await registered['kscript.restartServer']();
  assert.deepEqual(errors, []);
  const complete = (character = 21) => registered.completion.provideCompletionItems(doc, new Position(1, character), {});
  const fix = (await complete()).items.find(item => item.label === 'domain');
  assert.equal(fix.insertText, 'domain');
  if (rich) assert(registered.hover, 'A developer CLI with kscript/lsp 0.2.0 is required');
  if (registered.hover) {
    assert.equal(fix.kind, api.CompletionItemKind.Property);
    assert.match(fix.detail, /domain/);
    assert.match(fix.documentation, /email/);
  }
  assert.deepEqual(fix.range, new Range(new Position(1, 20), new Position(1, 25)));
  assert.equal(registered.issues[0].code, 'KS_FIELD');
  assert.deepEqual(registered.issues[0].range, fix.range);
  fs.writeFileSync(file, doc.text);
  // Require the CLI check to republish the diagnostic independently of LSP.
  registered.issues = [];
  await registered['kscript.checkFile']();
  assert.equal(registered.issues[0].code, 'KS_FIELD');
  assert.deepEqual(registered.issues[0].range, fix.range);

  function change(text) {
    doc.text = text;
    doc.version++;
    registered.change({ document: doc, contentChanges: [{ text }] });
  }
  const { statements } = require(path.join(dir, 'helpers'));
  const testsAt = uri => statements({ ...doc, uri, text: 'tes' }, new Position(0, 3));
  assert.deepEqual(testsAt(doc.uri), []);
  assert.deepEqual(testsAt({ ...suite, scheme: 'untitled' }), []);
  assert.deepEqual(testsAt(suite).map(item => item.label), ['test']);
  assert.match(testsAt(suite)[0].insertText.value, /assert\(/);
  const [mcp] = registered.mcp.provideMcpServerDefinitions();
  assert.equal(mcp.command, cli);
  assert.equal(mcp.cwd.fsPath, root);
  assert.deepEqual(mcp.args, ['mcp', '--env', 'local']);
  if (rich) await trustedFolder(change);
  if (registered.hover) await languageFeatures(change);
  if (rich) await projectNavigation(change);
  change('fn main() {\n    f\n}');
  const suggestions = (await complete(5)).items;
  const loop = suggestions.find(item => item.label === 'for');
  assert(loop, JSON.stringify(suggestions));
  assert.equal(loop.kind, 14);
  assert.deepEqual(loop.range, new Range(new Position(1, 4), new Position(1, 5)));
  assert.match(loop.insertText.value, /^for .* in /);
  for (const text of ['// f', 'x.f', 'echo "f']) {
    change('fn main() {\n' + text + '\n}');
    assert(!(await complete(text.length)).items.some(item => item.kind === 14));
  }
  change('/*\n f\n*/');
  assert(!(await complete(2)).items.some(item => item.kind === 14));
  const stale = complete(2);
  change('echo 1\n// who.do');
  assert.equal(await stale, undefined);
  assert.equal(await registered.completion.provideCompletionItems(doc, new Position(1, 9), { isCancellationRequested: true }), undefined);
  assert.deepEqual((await complete(9)).items, []);
  assert.deepEqual(registered.issues, []);
  change('echo 1;echo 2');
  const edits = await registered.format.provideDocumentFormattingEdits(doc, {}, {});
  assert.equal(edits[0].newText, 'echo 1\necho 2');
  assert.match(fs.readFileSync(file, 'utf8'), /who\.doman$/);
  change('echo "ok"');
  fs.writeFileSync(file, doc.text);
  await registered['kscript.run']();
  assert(registered.ran);

  fs.writeFileSync(suite.fsPath, 'fn testPass() { assert(true) }\nfn testFail() { assert(false) }');
  await registered['kscript.runTests']();
  const failed = 'testFail — KS_ASSERT — Execution failed';
  assert.deepEqual(results, [
    ['output', 'PASS testPass\r\n'], ['passed', 'testPass'],
    ['output', 'FAIL testFail\r\n'], ['failed', [failed]],
    ['failed', [failed]],
  ]);
  const [listed] = tests.values();
  assert.deepEqual([...listed.children.values()].map(t => [t.label, t.range.start]), [['testPass', 0], ['testFail', 1]]);
  results.length = 0;
  await registered.test({ include: [[...listed.children.values()][1]] }, token);
  assert.deepEqual(results, [['output', 'FAIL testFail\r\n'], ['failed', [failed]]]);
  results.length = 0;
  await registered.test({ exclude: [...tests.values()] }, token);
  assert.deepEqual(results, []);
  api.window.activeTextEditor = { document: { ...doc, uri: suite } };
  await registered['kscript.runTest'](suite, 'testPass');
  assert.deepEqual(results, [['output', 'PASS testPass\r\n'], ['passed', 'testPass']]);
  results.length = 0;
  fs.writeFileSync(suite.fsPath, 'assert(true)');
  api.window.activeTextEditor = { document: { ...doc, uri: suite } };
  await registered['kscript.runTestsInFile']();
  assert.deepEqual(results.at(-1), ['passed', 'sample.test.kscript']);
  api.window.activeTextEditor = { document: doc };
  const modules = workspace.findFiles;
  const simple = fileUri(path.join(root, 'pricing.kscript'));
  fs.writeFileSync(simple.fsPath, 'export fn price(): int => 1');
  workspace.findFiles = async () => [simple, doc.uri, suite, fileUri(path.join(root, '..', 'other.kscript'))];
  api.window.showQuickPick = async items => { assert.deepEqual(items, [{label: './pricing.kscript'}]); return items[0]; };
  api.window.showInputBox = async options => { assert(options.validateInput('bad-alias')); return 'pricing'; };
  const inserted = [];
  api.window.activeTextEditor.edit = action => action({ insert(at, text) { inserted.push([at, text]); } });
  await registered['kscript.import']();
  assert.deepEqual(inserted, [[new Position(0, 0), 'import "./pricing.kscript" as pricing\n']]);
  api.window.showInputBox = async () => { doc.version++; return 'pricing'; };
  await registered['kscript.import']();
  assert.equal(inserted.length, 1);
  workspace.findFiles = async () => { workspace.isTrusted = false; return []; };
  const before = errors.length;
  await registered['kscript.import']();
  assert.equal(errors.length, before);
  workspace.isTrusted = true;
  workspace.findFiles = modules;
  const starter = fileUri(path.join(root, 'starter.kscript'));
  api.window.showSaveDialog = async () => starter;
  api.window.showTextDocument = async uri => { registered.opened = uri; };
  await registered['kscript.newScript']();
  assert.equal(registered.opened, starter);
  fs.writeFileSync(starter.fsPath, 'echo "kept"');
  await assert.rejects(registered['kscript.newScript'](), { code: 'EEXIST' });
  assert.equal(fs.readFileSync(starter.fsPath, 'utf8'), 'echo "kept"');
  api.window.showQuickPick = async items => items[0];
  api.window.showOpenDialog = async () => [fileUri(root)];
  api.window.showInputBox = async () => 'NewApp';
  await registered['kscript.newProject']();
  assert.equal(registered.opened.fsPath, path.join(root, 'NewApp', 'main.kscript'));
  assert(fs.existsSync(registered.opened.fsPath));
  await assert.rejects(registered['kscript.newProject'](), /fresh application directory/);
  for (const {command} of manifest.contributes.commands) assert.equal(typeof registered[command], 'function', command);
  const editing = require(path.join(dir, 'editing.js'));
  const {closingTagFor} = require(path.join(dir, 'autoclose.js'));
  assert(editing.inHtml('let card = ```html\n<div>'));
  assert(!editing.inHtml('let card = ```html\n<div>\n```\n<div>'));
  assert(!editing.inHtml('let card = ```latex\n<div>'));
  assert.equal(closingTagFor('<div>', ''), 'div');
  assert.equal(closingTagFor('<input>', ''), null);
  assert.equal(closingTagFor('<div>', '</div>'), null);
  const symbol = line => ({range: {start: {line}}});
  assert.deepEqual(editing.dividerLines([symbol(9),symbol(2),symbol(9)]), [9]);
  const messages = [];
  let receive;
  const panel = {
    onDidDispose: noop,
    webview: { cspSource: 'https://webview.invalid', onDidReceiveMessage(cb) { receive = cb; },
      postMessage(message) { messages.push(message); } },
  };
  await registered.makePane.resolveWebviewView(panel);
  assert.match(panel.webview.html, /Content-Security-Policy/);
  await receive({type:'ready'});
  const {stdout} = await execFile(cli, ['make', '--list', '--json'], {cwd: root});
  const generators = messages.at(-1).types.map(t => t.type);
  assert.deepEqual(generators.sort(), JSON.parse(stdout).result.templates.map(t => t.type).sort());
  assert(generators.includes('guard') && generators.includes('middleware'));
  const make = name => receive({type:'make', kind:'model', name});
  const opened = registered.opened;
  fs.writeFileSync(path.join(root, 'kscript.json'), '{"schemaVersion":1,"dependencies":{}}');
  workspace.getWorkspaceFolder = () => ({uri: fileUri(path.join(root, 'extension'))});
  await make('Parent');
  assert.equal(messages.at(-1).ok, false);
  assert.match(messages.at(-1).message, /project folder/);
  api.window.showQuickPick = async items => items.find(item => item.label === 'model');
  await registered['kscript.make']();
  assert.match(errors.pop(), /project folder/);
  workspace.getWorkspaceFolder = () => ({uri: fileUri(root)});
  await make('../Escape');
  assert.equal(messages.at(-1).ok, false);
  await receive({type:'openFile', file:'../other.kscript'});
  assert.equal(registered.opened, opened);
  await make('BlogPost');
  assert.equal(messages.at(-1).ok, true, JSON.stringify(messages.at(-1)));
  assert.equal(registered.opened.fsPath, path.join(root, messages.at(-1).files[0]));
  assert(fs.existsSync(registered.opened.fsPath));
  await registered['kscript.make']();
  assert.match(registered.opened.fsPath, /new-app\.kscript$/);
  fs.unlinkSync(path.join(root, 'kscript.json'));
  const { launch, adapter } = registered;
  const initial = launch.resolveDebugConfiguration(null, {});
  assert.deepEqual(initial, { type: 'kscript', request: 'launch', name: 'Debug KScript File', program: '${file}' });
  const resolve = program => launch.resolveDebugConfigurationWithSubstitutedVariables(null, { ...initial, program });
  const configuration = await resolve(file);
  assert.equal(configuration.program, file);
  const start = async change => {
    const ready = await launch.resolveDebugConfigurationWithSubstitutedVariables(folder, { ...initial, program: file, ...change });
    return ready && { ready, adapter: await adapter.createDebugAdapterDescriptor({ configuration: ready }) };
  };
  const spawn = async () => (await start()).adapter;
  const folder = { uri: fileUri(root) };
  const home = fs.realpathSync(root);
  assert.deepEqual(await spawn(), new Program(cli, ['debug', '--env', 'dev'], { cwd: home }));
  assert.equal(await resolve('relative.kscript'), null);
  assert.equal(await resolve(file + '.kscript'), null);
  assert.equal(launch.resolveDebugConfiguration(null, { ...initial, debugServer: 9999 }), null);
  await debugRights({ start, folder, home, launch, adapter, initial });
  configured = 'kscript';
  await assert.rejects(spawn(), /absolute path/);
  configured = path.join(root, 'missing');
  await assert.rejects(spawn(), /developer CLI/);
  await registered['kscript.restartServer']();
  assert.match(status.text, /warning/);
  assert.equal(registered.completion, undefined);
  configured = cli;
  await registered['kscript.restartServer']();
  assert.match(status.text, /check/);
  workspace.isTrusted = false;
  assert.deepEqual(registered.mcp.provideMcpServerDefinitions(), []);
  assert.equal(await complete(), undefined);
  results.length = 0;
  await registered['kscript.runTests']();
  assert.deepEqual(results, []);
  assert.equal(await start(), null);
  await assert.rejects(adapter.createDebugAdapterDescriptor({ configuration }), /trusted workspace/);
  assert.equal(launch.resolveDebugConfiguration(null, {}), null);
}

async function debugRights({ start, folder, home, launch, adapter, initial }) {
  api.window.showInformationMessage = noop;
  assert.deepEqual(questions, []);
  for (const name of ['data', 'app', 'app/part']) fs.mkdirSync(path.join(home, name), { recursive: true });
  const outside = fs.realpathSync(path.dirname(home));
  const program = path.join(home, 'app/part/tool.kscript');
  fs.writeFileSync(program, 'echo 1\n');
  // Nothing starts before a person agrees.
  const reads = { grants: ['--read', 'data'] };
  answer = undefined;
  assert.equal(await start(reads), null);
  assert.deepEqual(questions.pop().lines, ['Read files below ' + path.join(home, 'data')]);
  answer = 'Allow Once';
  const args = ['debug', '--env', 'dev', '--read', path.join(home, 'data')];
  const once = await start(reads);
  assert.deepEqual(once.adapter, new Program(cli, args, { cwd: home }));
  assert.equal(once.ready.grants, undefined);
  // Agreed for one start, and by a person alone.
  await assert.rejects(adapter.createDebugAdapterDescriptor({ configuration: once.ready }));
  await assert.rejects(adapter.createDebugAdapterDescriptor({ configuration: { ...once.ready, kscriptSession: 'made up' } }));
  const claimed = await start({ kscriptSession: once.ready.kscriptSession });
  assert.deepEqual(claimed.adapter.args, ['debug', '--env', 'dev']);
  assert.equal(questions.length, 1);
  // What is remembered is exactly this: any other right asks again.
  answer = 'Always for This Folder';
  await start(reads);
  questions.length = 0;
  answer = undefined;
  assert.deepEqual((await start(reads)).adapter.args, args);
  assert.deepEqual((await start({ grants: ['--read', path.join(home, 'data')] })).adapter.args, args);
  assert.deepEqual(questions, []);
  assert.equal(await start({ grants: ['--read', 'app'] }), null);
  assert.equal(await start({ grants: [...reads.grants, '--connect', '127.0.0.1:5432'] }), null);
  assert.equal(await start({ grants: ['--read', path.join(home, 'data')], program }), null);
  assert.equal(questions.length, 3);
  assert.equal(questions[1].lines[1], 'Connect to 127.0.0.1:5432');
  await registered['kscript.forgetDebugRights']();
  assert.equal(await start(reads), null);
  // What can run programs or change files is asked each time.
  for (const grants of [['--exec', cli], ['--service', cli], ['--edit', 'data']]) {
    questions.length = 0;
    answer = 'Always for This Folder';
    assert.equal(await start({ grants }), null);
    answer = 'Allow Once';
    assert(await start({ grants }));
    assert(await start({ grants }));
    assert.equal(questions.length, 3);
    assert(questions.every(q => q.choices.length === 1));
  }
  questions.length = 0;
  assert(await start({ grants: ['--read', outside, '--read-env', 'TOKEN'], env: { TOKEN: 'x' } }));
  assert.equal(questions[0].lines.length, 3);
  assert.match(questions[0].lines[1], /outside/);
  // Refused without a question.
  questions.length = 0;
  const bad = [
    { grants: '--read data' }, { grants: ['--read'] }, { grants: ['--read', '--write'] }, { grants: ['--read', 'missing'] },
    { grants: ['--listen-public', '0.0.0.0:80'] }, { grants: ['--workers', '2'] }, { grants: ['toString', 'x'] },
    { grants: ['--connect', 'a:1\nRead nothing'] }, { grants: ['--connect', 'a:1\u202e'] },
    { environment: 'prod' }, { environment: 'ci' }, { cwd: '..' }, { cwd: 'missing' }, { cwd: 3 },
    { program: path.join(outside, 'other.kscript') },
  ];
  for (const change of bad) {
    const before = errors.length;
    assert.equal(await start(change), null, JSON.stringify(change));
    assert.equal(errors.length, before + 1);
  }
  assert.deepEqual(questions, []);
  assert.equal(launch.resolveDebugConfiguration(folder, { ...initial, args: ['${env:SECRET}'] }), null);
  // The folder of the nearest kscript.json, or the one that is named.
  assert.equal((await start({ program })).adapter.options.cwd, path.join(home, 'app/part'));
  fs.writeFileSync(path.join(home, 'app/kscript.json'), '{}');
  const near = await start({ program, environment: 'local', args: ['a'] });
  assert.equal(near.adapter.options.cwd, path.join(home, 'app'));
  assert.equal(near.ready.cwd, path.join(home, 'app'));
  assert.deepEqual(near.adapter.args, ['debug', '--env', 'local']);
  assert.deepEqual(near.ready.args, ['a']);
  assert.equal((await start({ program, cwd: 'data' })).adapter.options.cwd, path.join(home, 'data'));
  fs.rmSync(path.join(home, 'app'), { recursive: true });
}

exercise().finally(extension.deactivate).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
