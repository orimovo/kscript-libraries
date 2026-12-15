// Minimal VS Code surface for testing the packaged extension with a real CLI.
// The optional host test also exercises VS Code's own task and provider APIs.
'use strict';
const assert = require('node:assert/strict');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const [root, cli] = process.argv.slice(2);
const dir = path.join(root, 'extension');
const manifest = require(path.join(dir, 'package.json'));
assert.equal(manifest.capabilities.untrustedWorkspaces.supported, false);
assert.equal(manifest.contributes.configuration.properties['kscript.server.path'].scope, 'machine');
assert.deepEqual(manifest.contributes.languages.map(l => l.extensions), [['.kscript']]);
assert.equal(manifest.contributes.keybindings[0].key, 'ctrl+f5');
const file = path.join(root, 'file with spaces.kscript');
const doc = {
  version: 1, languageId: 'kscript', text: 'let who: email = "Joan@Example.COM"\r\necho "🧭"; echo who.doman',
  uri: { fsPath: file, toString: () => pathToFileURL(file).href },
  getText() { return this.text; },
  positionAt(n) {
    const lines = this.text.slice(0, n).split('\n');
    return new Position(lines.length - 1, lines.at(-1).length);
  },
};
class Position { constructor(line, character) { Object.assign(this, { line, character }); } }
class Range { constructor(start, end) { Object.assign(this, { start, end }); } }
class Program { constructor(command, args, options) { Object.assign(this, { command, args, options }); } }

let configured = cli;
const errors = [];
const registered = {};
const capture = key => (_type, provider) => { registered[key] = provider; };
const workspace = {
  isTrusted: false, textDocuments: [doc],
  getConfiguration: () => ({ get: () => configured }),
  getWorkspaceFolder: () => ({ uri: { fsPath: root } }),
  onDidOpenTextDocument() {}, onDidCloseTextDocument() {},
  onDidChangeTextDocument(cb) { registered.change = cb; },
};
const api = {
  workspace, Position, Range, DebugAdapterExecutable: Program, ProcessExecution: Program,
  window: { activeTextEditor: { document: doc }, showErrorMessage: message => errors.push(message) },
  commands: { registerCommand: (name, cb) => { registered[name] = cb; } },
  debug: { registerDebugConfigurationProvider: capture('launch'), registerDebugAdapterDescriptorFactory: capture('adapter') },
  languages: {
    match: () => true, registerCompletionItemProvider: capture('completion'),
    registerDocumentFormattingEditProvider: capture('format'),
    createDiagnosticCollection: () => ({ set: (_uri, items) => { registered.issues = items; }, clear() {} }),
  },
  Diagnostic: class { constructor(range) { this.range = range; } }, DiagnosticSeverity: { Error: 0 },
  CompletionItem: class { constructor(label) { this.label = label; } },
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
const extension = require(path.join(dir, 'extension.js'));

async function exercise() {
  const context = { extension: { packageJSON: manifest }, subscriptions: [] };
  await extension.activate(context);
  assert.deepEqual(registered, {});
  workspace.isTrusted = true;
  await extension.activate(context);
  assert.deepEqual(errors, []);
  const complete = (character = 21) => registered.completion.provideCompletionItems(doc, new Position(1, character), {});
  const fix = (await complete()).items.find(item => item.label === 'domain');
  assert.equal(fix.insertText, 'domain');
  assert.deepEqual(fix.range, new Range(new Position(1, 20), new Position(1, 25)));
  assert.equal(registered.issues[0].code, 'KS_FIELD');
  assert.deepEqual(registered.issues[0].range, fix.range);
  fs.writeFileSync(file, doc.text);
  await registered['kscript.checkFile']();
  assert.deepEqual(registered.issues[0].range, fix.range);

  function change(text) {
    doc.text = text;
    doc.version++;
    registered.change({ document: doc, contentChanges: [{ text }] });
  }
  change('echo 1\n// who.do');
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

  const { launch, adapter } = registered;
  const initial = launch.resolveDebugConfiguration(null, {});
  assert.deepEqual(initial, { type: 'kscript', request: 'launch', name: 'Debug KScript File', program: '${file}' });
  const resolve = program => launch.resolveDebugConfigurationWithSubstitutedVariables(null, { ...initial, program });
  const configuration = await resolve(file);
  assert.equal(configuration.program, file);
  const spawn = () => adapter.createDebugAdapterDescriptor({ configuration });
  assert.deepEqual(await spawn(), new Program(cli, ['debug', '--env', 'dev'], { cwd: root }));
  assert.equal(await resolve('relative.kscript'), null);
  assert.equal(await resolve(file + '.kscript'), null);
  assert.equal(launch.resolveDebugConfiguration(null, { ...initial, debugServer: 9999 }), null);
  configured = 'kscript';
  await assert.rejects(spawn(), /absolute path/);
  configured = path.join(root, 'missing');
  await assert.rejects(spawn(), /developer CLI/);
  workspace.isTrusted = false;
  await assert.rejects(spawn(), /trusted workspace/);
  assert.equal(launch.resolveDebugConfiguration(null, {}), null);
}

exercise().finally(extension.deactivate).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
