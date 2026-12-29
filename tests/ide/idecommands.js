// Exercise the command handlers from an unpacked VSIX with a real developer
// CLI. Intercept Serve at the ProcessExecution boundary, before binding.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const [root, cli] = process.argv.slice(2);
const extension = path.join(root, 'extension');
const file = fsPath => ({ scheme: 'file', fsPath });
const folder = name => ({ name, uri: file(path.join(root, name)) });
const first = folder('other project');
const selected = folder('my project');
const cwd = selected.uri.fsPath;
const source = file(path.join(cwd, 'start.kscript'));
const child = file(path.join(cwd, 'module.kscript'));
const other = file(path.join(first.uri.fsPath, 'example.kscript'));
const dependency = file(path.join(cwd, 'package', 'lib.kscript'));
const link = file(path.join(cwd, 'linked.kscript'));
const tasks = [], edits = [], warnings = [], opened = [], inputs = [], actions = [], previews = [];
let changed, terminal, ended, selectedFolder, setup, existing = [], afterFormat;
const handlers = new Map();
const diagnostics = new Map();
const disposable = { dispose() {} };

class Range {
  constructor(start, end) { Object.assign(this, { start, end }); }
  isEqual(other) { return this.start === other.start && this.end === other.end; }
}
function document(uri) {
  return {
    uri, version: 1, languageId: 'kscript', positionAt: n => n,
    getText: () => fs.readFileSync(uri.fsPath, 'utf8'),
    save() { this.isDirty = false; return true; },
  };
}
const active = document(source);
const unrelated = { ...document(other), isDirty: true, save: () => assert.fail('saved another root') };
const workspace = {
  isTrusted: true, workspaceFolders: [first, selected], textDocuments: [active, unrelated],
  getWorkspaceFolder: uri => workspace.workspaceFolders.find(f => uri.fsPath.startsWith(f.uri.fsPath + path.sep)),
  onDidChangeTextDocument: cb => { changed = cb; return disposable; },
  openTextDocument(uri) {
    opened.push(uri.fsPath);
    return workspace.textDocuments.find(d => d.uri.fsPath === uri.fsPath) || document(uri);
  },
  findFiles(pattern) {
    assert.equal(pattern.folder, selected);
    return [source, child, other, dependency, ...(process.platform === 'win32' ? [] : [link])];
  },
  applyEdit(edit) { edits.push(edit.changes); return true; },
};
const window = {
  activeTextEditor: { document: active },
  showWorkspaceFolderPick: () => selectedFolder,
  registerTerminalLinkProvider: provider => { terminal = provider; return disposable; },
  showTextDocument: (doc, options) => { opened.push([doc.uri.fsPath, options.selection]); },
  setStatusBarMessage: () => {},
  showWarningMessage: message => warnings.push(message), showErrorMessage: message => warnings.push(message),
  showQuickPick(items, options) {
    previews.push(options.title);
    const action = actions.shift();
    if (!action) return;
    const item = items.find(i => i.label.replace(/^\$\(\w+\) /, '') === action);
    assert(item, action + ' is missing in ' + JSON.stringify(items));
    return item;
  },
  showInputBox({ validateInput }) {
    for (const invalid of ['0', '01', '1e2', '65536', '1 --exec /bin/sh']) assert(validateInput(invalid));
    return inputs.shift();
  },
};
const vscode = {
  workspace, window, Range, Uri: { file, parse: value => value }, EndOfLine: { CRLF: 2 },
  Selection: class {
    constructor(line, start, endLine, end) { Object.assign(this, { line, start, endLine, end }); }
  },
  env: { openExternal: url => { setup = url; } },
  commands: {
    registerCommand(id, fn) { handlers.set(id, fn); return disposable; },
    executeCommand(id) { assert.equal(id, 'kscript.runTestsInFile'); return 'tests'; },
  },
  languages: {
    createDiagnosticCollection: () => ({
      clear: () => diagnostics.clear(), get: uri => diagnostics.get(uri.fsPath),
      set: (uri, list) => diagnostics.set(uri.fsPath, list),
    }),
    getDiagnostics: () => existing,
  },
  Diagnostic: class { constructor(range, message) { Object.assign(this, { range, message }); } },
  DiagnosticSeverity: { Error: 0 },
  RelativePattern: class { constructor(folder) { this.folder = folder; } },
  WorkspaceEdit: class {
    changes = [];
    replace(uri, range, text) { this.changes.push([uri.fsPath, text]); }
  },
  TaskScope: { Global: 2 }, TaskRevealKind: { Always: 1 },
  ProcessExecution: class {
    constructor(process, args, options) { Object.assign(this, { process, args, options }); }
  },
  Task: class {
    constructor(definition, scope, name, source, execution, matchers) {
      Object.assign(this, { definition, scope, name, source, execution, matchers });
    }
  },
  tasks: {
    onDidEndTask(cb) { ended = cb; return { dispose() { ended = undefined; } }; },
    async executeTask(task) {
      tasks.push(task);
      const { process, args, options } = task.execution;
      assert.equal(process, cli);
      assert.equal(options.shell, undefined);
      assert.deepEqual(task.matchers, ['$kscript', '$kscript-single']);
      if (!task.isBackground) {
        const { stdout } = await execFile(process, args, { ...options, timeout: 5000 });
        assert.match(stdout, /hello/);
      }
      ended?.({ execution: { task } });
    },
  },
};

async function format(doc) {
  // A newer CLI writes the file it is given, so give it a copy.
  const copy = path.join(root, 'buffer.kscript');
  fs.writeFileSync(copy, doc.getText());
  const args = ['fmt', copy, '--env', 'dev', '--json'];
  const { stdout } = await execFile(cli, args, { cwd, timeout: 5000 });
  afterFormat?.(doc);
  return [{ range: new Range(0, doc.getText().length), newText: JSON.parse(stdout).result.formatted }];
}

async function exercise() {
  // The temporary vscode module is shared with check.js in the unpacked copy.
  global.testEditor = vscode;
  const stub = path.join(extension, 'node_modules', 'vscode', 'index.js');
  if (!fs.existsSync(stub)) {
    fs.mkdirSync(path.dirname(stub), { recursive: true });
    fs.writeFileSync(stub, 'module.exports = global.testEditor;', { flag: 'wx' });
  }
  const { registerCommands } = require(path.join(extension, 'commands'));
  const { readCatalog } = require(path.join(extension, 'commandPicker'));
  registerCommands(vscode, { subscriptions: [] }, {
    executable: () => cli, execFile, activeFile: () => window.activeTextEditor.document, format,
  });
  const command = name => handlers.get('kscript.' + name)();
  fs.mkdirSync(path.dirname(dependency.fsPath), { recursive: true });
  fs.mkdirSync(first.uri.fsPath);
  fs.writeFileSync(path.join(cwd, 'kscript.json'),
    JSON.stringify({ schemaVersion: 1, main: 'start.kscript', dependencies: {} }));
  fs.writeFileSync(path.join(cwd, 'package', 'kscript.json'), '{}');
  fs.writeFileSync(source.fsPath, 'echo "hello";echo "🧭"\n');
  for (const uri of [child, other, dependency]) fs.writeFileSync(uri.fsPath, 'echo 1;echo 2');
  if (process.platform !== 'win32') fs.symlinkSync(other.fsPath, link.fsPath);
  active.isDirty = true;
  await command('runProject');
  assert.equal(active.isDirty, false);
  assert.equal(tasks[0].scope, selected);
  assert.equal(tasks[0].execution.options.cwd, cwd);
  assert.deepEqual(tasks[0].execution.args, ['run', '.', '--env', 'dev']);
  active.isDirty = true;
  active.save = () => false;
  await command('runProject');
  assert.match(warnings.pop(), /start\.kscript/);
  active.save = () => { workspace.isTrusted = false; return true; };
  await command('runProject');
  await command('runCommand');
  await command('showSetup');
  assert.equal(setup, undefined);
  assert.equal(previews.length, 0);
  workspace.isTrusted = true;
  active.isDirty = false;
  window.activeTextEditor = undefined;
  await command('runProject');
  assert.equal(tasks.length, 1);
  selectedFolder = selected;
  await command('run');
  assert.equal(tasks.at(-1).scope, selected);
  window.activeTextEditor = { document: active };
  await command('showSetup');
  assert.equal(setup, 'https://github.com/orimovo/kscript-lang#install-kscript');

  actions.push('run', '--gc-stats', 'Run');
  await command('runCommand');
  assert.deepEqual(tasks.at(-1).execution.args, ['run', '.', '--gc-stats', '--env', 'dev']);
  assert.equal(previews.at(-1), 'kscript run . --gc-stats --env dev');
  const count = tasks.length;
  actions.push('serve', '--read');
  await command('runCommand');
  assert.equal(tasks.length, count, 'cancelled picker ran a command');
  actions.push('--listen', 'Run');
  inputs.push('1 --exec /bin/sh');
  await command('serve');
  assert(tasks.at(-1).isBackground);
  assert.deepEqual(tasks.at(-1).execution.args,
    ['run', '.', '--serve', '--listen', '127.0.0.1:8080', '--workers', '1', '--env', 'dev']);
  actions.push('serve', '--listen', '--workers', '--read', 'Run');
  inputs.push('9090', '3');
  await command('runCommand');
  assert.deepEqual(tasks.at(-1).execution.args,
    ['run', '.', '--serve', '--listen', '127.0.0.1:9090', '--workers', '3', '--read', 'data', '--env', 'dev']);
  const fake = async () => ({ stdout: JSON.stringify({
    schemaVersion: 1, result: { commands: ['deploy', '--exec', 'run', 'update', 'make; echo hi'] },
  }) });
  assert.deepEqual((await readCatalog(cli, cwd, fake)).map(item => item.label), ['run']);
  await assert.rejects(readCatalog(cli, cwd, async () => ({ stdout: '{}' })), /catalogue/);

  await command('formatProject');
  assert.deepEqual(edits, [[[source.fsPath, 'echo "hello"\necho "🧭"\n'], [child.fsPath, 'echo 1\necho 2']]]);
  assert.deepEqual(opened, [source.fsPath, child.fsPath]);
  afterFormat = () => active.version++;
  await command('formatProject');
  assert.equal(edits.length, 1, 'applied a stale edit');
  assert.match(warnings.at(-1), /changed/);

  fs.writeFileSync(source.fsPath, 'import "./module.kscript" as m\necho m.known()');
  fs.writeFileSync(child.fsPath, 'export fn known(): int => missing');
  await command('check');
  assert.equal(diagnostics.get(child.fsPath)[0].code, 'KS_NAME');
  // Newer CLIs also check unreferenced files. Fix the child before isolating the entry error.
  fs.writeFileSync(child.fsPath, 'export fn known(): int => 1');
  const invalid = 'echo "🧭"; echo missing';
  fs.writeFileSync(source.fsPath, invalid);
  await command('check');
  assert.equal(diagnostics.size, 1);
  const [issue] = diagnostics.get(source.fsPath);
  assert.equal(issue.code, 'KS_NAME');
  assert.equal(invalid.slice(issue.range.start, issue.range.end), 'missing');
  existing = [issue];
  await command('check');
  assert.equal(diagnostics.size, 0, 'duplicated an editor diagnostic');
  existing = [];
  await command('check');
  changed({ document: active });
  assert.equal(diagnostics.size, 0);
  fs.writeFileSync(source.fsPath, 'echo "hello"');
  await command('check');
  assert.equal(diagnostics.size, 0);
  fs.writeFileSync(source.fsPath, invalid);
  const bytes = Buffer.byteLength(invalid.slice(0, invalid.indexOf('missing')));
  const [location] = terminal.provideTerminalLinks({ line: '  ' + source.fsPath + ' (byte ' + bytes + ')' });
  await terminal.handleTerminalLink(location);
  assert.equal(opened.at(-1)[1].start, invalid.indexOf('missing'));
  assert.deepEqual(terminal.provideTerminalLinks({ line: '  ../x.kscript (byte 1)' }), []);
  const previous = opened.length;
  await terminal.handleTerminalLink({ file: path.resolve(root, '..', 'outside.kscript'), offset: 0 });
  assert.equal(opened.length, previous);

  window.activeTextEditor = { document: {
    languageId: 'kscript', uri: { scheme: 'untitled' }, version: 1, getText: () => 'echo "hello"',
  } };
  await command('run');
  assert.equal(ended, undefined);
  assert.equal(fs.existsSync(tasks.at(-1).execution.options.cwd), false);
  window.activeTextEditor = { document: document(file(path.join(cwd, 'sample.test.kscript'))) };
  assert.equal(await command('run'), 'tests');

  const starter = file(path.join(cwd, 'first script.kscript'));
  const editor = { document: document(starter) };
  window.showSaveDialog = () => starter;
  window.showTextDocument = () => editor;
  const fresh = await command('newScript');
  const { line, start, end } = editor.selection;
  assert.equal(fresh.getText().split('\n')[line].slice(start, end), 'Hello from KScript');
  const { stdout } = await execFile(cli, [starter.fsPath, '--env', 'dev'], { cwd, timeout: 5000 });
  assert.equal(stdout.trim(), 'Hello from KScript\n1\n2\n3');
  console.log('KScript native project commands passed');
}

exercise().catch(error => { console.error(error); process.exitCode = 1; });
