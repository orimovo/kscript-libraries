'use strict';

const vscode = require('vscode');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const { client } = require('./lsp');

const { workspace, window, languages, commands } = vscode;
const selector = { language: 'kscript', scheme: 'file' };
const position = p => new vscode.Position(p.line, p.character);
const range = r => new vscode.Range(position(r.start), position(r.end));
let server;

function executable() {
  const configured = workspace.getConfiguration('kscript').get('server.path');
  const name = process.platform === 'win32' ? 'kscript.exe' : 'kscript';
  const file = configured || path.join(os.homedir(), '.kscript', 'bin', name);
  if (!path.isAbsolute(file) || (process.platform === 'win32' && path.parse(file).root.length < 2)) {
    throw new Error('Set kscript.server.path to the absolute path of the KScript executable.');
  }
  return file;
}

function diagnostic(issue, span) {
  const item = new vscode.Diagnostic(span, issue.message || issue.code, vscode.DiagnosticSeverity.Error);
  item.code = issue.code;
  item.source = 'kscript';
  return item;
}

function cwd(doc) {
  return workspace.getWorkspaceFolder(doc.uri)?.uri.fsPath || path.dirname(doc.uri.fsPath);
}

async function invoke(action, file, doc) {
  if (!workspace.isTrusted) throw new Error('KScript requires a trusted workspace.');
  try {
    const result = await execFile(executable(), [action, file, '--env', 'dev'], {
      cwd: cwd(doc), windowsHide: true, timeout: 15000, maxBuffer: 16 * 1024 * 1024,
    });
    return JSON.parse(result.stdout).result;
  } catch (error) {
    if (error.code === 3 || error.code === 2) return JSON.parse(error.stdout);
    throw error;
  }
}

async function format(doc, _options, token) {
  if (!workspace.isTrusted || token.isCancellationRequested) return [];
  // The formatter accepts a filename. Never overwrite a user's file or format a stale save.
  const version = doc.version;
  const text = doc.getText();
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'kscript-fmt-'));
  try {
    const file = path.join(dir, 'buffer.kscript');
    await fs.writeFile(file, text, { flag: 'wx', mode: 0o600 });
    const result = await invoke('fmt', file, doc);
    if (doc.version !== version || doc.isClosed || token.isCancellationRequested) return [];
    if (typeof result.formatted !== 'string') {
      const issue = result.diagnostics[0];
      throw new Error(issue.message || issue.code);
    }
    const span = new vscode.Range(doc.positionAt(0), doc.positionAt(text.length));
    return [vscode.TextEdit.replace(span, result.formatted)];
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
}

async function activeFile() {
  const doc = window.activeTextEditor?.document;
  if (!workspace.isTrusted || !doc || !languages.match(selector, doc) || !doc.uri.fsPath.endsWith('.kscript')) return;
  if (doc.isDirty && !(await doc.save())) return;
  if (!doc.isClosed && !doc.isDirty && workspace.isTrusted) return doc;
}

async function run() {
  const doc = await activeFile();
  if (!doc) return;
  const file = doc.uri.fsPath;
  const execution = new vscode.ProcessExecution(executable(), [file, '--env', 'dev'], { cwd: cwd(doc) });
  const scope = workspace.getWorkspaceFolder(doc.uri) || vscode.TaskScope.Global;
  const task = new vscode.Task({ type: 'kscript', file }, scope, 'Run Script', 'kscript', execution, []);
  task.presentationOptions = { reveal: vscode.TaskRevealKind.Always, clear: true };
  await vscode.tasks.executeTask(task);
}

function registerDebugger(context) {
  const { debug } = vscode;
  const initial = context.extension.packageJSON.contributes.debuggers[0].initialConfigurations[0];
  context.subscriptions.push(debug.registerDebugConfigurationProvider('kscript', {
    resolveDebugConfiguration(_folder, config) {
      if (!workspace.isTrusted) return null;
      if (!config.request && !config.name) Object.assign(config, initial);
      if (config.request !== 'launch' || config.debugServer !== undefined) {
        window.showErrorMessage('KScript supports launching the active file with the installed CLI.');
        return null;
      }
      return config;
    },
    async resolveDebugConfigurationWithSubstitutedVariables(_folder, config) {
      const doc = await activeFile();
      if (!doc || typeof config.program !== 'string' || !path.isAbsolute(config.program)
          || path.relative(doc.uri.fsPath, config.program) !== '') {
        window.showErrorMessage('Open the .kscript file to debug and use ${file} as the program.');
        return null;
      }
      return config;
    },
  }), debug.registerDebugAdapterDescriptorFactory('kscript', {
    async createDebugAdapterDescriptor(session) {
      if (!workspace.isTrusted) throw new Error('KScript debugging requires a trusted workspace.');
      const file = executable();
      try {
        await fs.access(file, fs.constants.X_OK);
      } catch {
        throw new Error('Install the KScript developer CLI or set kscript.server.path to its executable.');
      }
      return new vscode.DebugAdapterExecutable(file, ['debug', '--env', 'dev'], {
        cwd: session.workspaceFolder?.uri.fsPath || path.dirname(session.configuration.program),
      });
    },
  }));
}

async function activate(context) {
  if (!workspace.isTrusted) return;
  registerDebugger(context);
  const issues = languages.createDiagnosticCollection('kscript');
  const documents = new Map();
  const checked = new WeakMap();

  async function check() {
    const doc = await activeFile();
    if (!doc) return;
    const version = doc.version;
    const { diagnostics } = await invoke('check', doc.uri.fsPath, doc);
    if (doc.isClosed || doc.version !== version) return;
    checked.set(doc, version);
    const bytes = Buffer.from(doc.getText());
    // CLI ranges are UTF-8 bytes. The editor and LSP use UTF-16 code units.
    const at = offset => doc.positionAt(bytes.toString('utf8', 0, offset ?? 0).length);
    issues.set(doc.uri, diagnostics.map(issue => {
      if (issue.file && path.relative(path.toNamespacedPath(path.resolve(cwd(doc), issue.file)), path.toNamespacedPath(doc.uri.fsPath)) !== '') {
        return diagnostic({ ...issue, message: issue.file + ' — ' + (issue.message || issue.code) },
          new vscode.Range(0, 0, 0, 0));
      }
      return diagnostic(issue, new vscode.Range(at(issue.start), at(issue.end)));
    }));
    if (!diagnostics.length) window.setStatusBarMessage('KScript check passed', 3000);
  }

  context.subscriptions.push(issues,
    commands.registerCommand('kscript.run', run),
    commands.registerCommand('kscript.checkFile', check),
    languages.registerDocumentFormattingEditProvider(selector, { provideDocumentFormattingEdits: format }));

  function publish({ uri, version, diagnostics }) {
    const doc = documents.get(uri);
    if (!doc || doc.version !== version || checked.get(doc) === version) return;
    // Isolated LSP buffers cannot resolve imports. Check File resolves the saved graph.
    issues.set(doc.uri, diagnostics.filter(i => i.code !== 'KS_IMPORT').map(i => diagnostic(i, range(i.range))));
  }

  function close(doc) {
    const uri = doc.uri.toString();
    if (documents.delete(uri)) server.send('textDocument/didClose', { textDocument: { uri } });
    issues.delete(doc.uri);
  }

  function sync(doc) {
    if (!workspace.isTrusted || !languages.match(selector, doc)) return;
    const uri = doc.uri.toString();
    const textDocument = { uri, version: doc.version };
    const text = doc.getText();
    // Full replacements keep multi-cursor edits atomic even across UTF-16 surrogate pairs.
    const sent = documents.has(uri)
      ? server.send('textDocument/didChange', { textDocument, contentChanges: [{ text }] })
      : documents.size < 64 && server.send('textDocument/didOpen', {
        textDocument: { ...textDocument, languageId: doc.languageId, text },
      });
    if (sent) documents.set(uri, doc);
    else close(doc);
  }

  async function complete(doc, at, token) {
    const uri = doc.uri.toString();
    const version = doc.version;
    if (!workspace.isTrusted || !documents.has(uri) || token.isCancellationRequested) return;
    const reply = await server.request('textDocument/completion', {
      textDocument: { uri }, position: { line: at.line, character: at.character },
    });
    if (doc.isClosed || doc.version !== version || token.isCancellationRequested) return;
    return new vscode.CompletionList(reply.items.map(({ label, textEdit }) => {
      const item = new vscode.CompletionItem(label);
      item.range = range(textEdit.range);
      item.insertText = textEdit.newText;
      return item;
    }), reply.isIncomplete);
  }

  function failed(error) {
    documents.clear();
    issues.clear();
    window.showErrorMessage('KScript LSP failed. Check kscript.server.path and reload the window. ' + error.message);
  }
  try {
    server = client(executable(), publish, failed);
  } catch (error) {
    failed(error);
    return;
  }
  const capabilities = await server.start().catch(() => undefined);
  if (!capabilities) return;
  context.subscriptions.push(workspace.onDidOpenTextDocument(sync),
    workspace.onDidChangeTextDocument(event => { if (event.contentChanges.length) sync(event.document); }),
    workspace.onDidCloseTextDocument(close),
    languages.registerCompletionItemProvider(selector, { provideCompletionItems: complete },
      ...capabilities.completionProvider.triggerCharacters));
  workspace.textDocuments.forEach(sync);
}

module.exports = { activate, deactivate: () => server?.stop() };
