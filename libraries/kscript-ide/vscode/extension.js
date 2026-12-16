'use strict';

const vscode = require('vscode');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { execFile: runFile } = require('node:child_process');
const { registerEditing } = require('./editing');
const { registerMake } = require('./make');
const { registerCommands } = require('./commands');
const { registerHelpers } = require('./helpers');
const { client } = require('./lsp');
const { selected, selectProject, projectFiles } = require('./project');
const { registerDocs } = require('./docs');
const { range, registerProviders } = require('./providers');
const { isTest, registerTests } = require('./testing');

const { workspace, window, languages, commands } = vscode;
const selector = { language: 'kscript', scheme: 'file' };
let shutdown;

// Some editor hosts wrap execFile and lose its custom promisifier. Capture
// both streams explicitly, including diagnostics on nonzero exits.
function execFile(file, args, options) {
  return new Promise((resolve, reject) => {
    runFile(file, args, options, (error, stdout, stderr) => {
      if (error) reject(Object.assign(error, { stdout, stderr }));
      else resolve({ stdout, stderr });
    });
  });
}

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

async function invoke(action, file, doc, signal, filter) {
  if (!workspace.isTrusted) throw new Error('KScript requires a trusted workspace.');
  try {
    const result = await execFile(executable(), [action, file, ...(filter ? ['--filter', filter] : []), '--env', 'dev', '--json'], {
      cwd: cwd(doc), signal, windowsHide: true, timeout: action === 'test' ? 120000 : 15000, maxBuffer: 16 * 1024 * 1024,
    });
    return JSON.parse(result.stdout).result;
  } catch (error) {
    if (error.code === 1 && action === 'test') return JSON.parse(error.stdout).result;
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

function registerDebugger(context) {
  const { debug } = vscode;
  const initial = context.extension.packageJSON.contributes.debuggers[0].initialConfigurations[0];
  context.subscriptions.push(commands.registerCommand('kscript.debug', async () => {
    const doc = await activeFile();
    if (doc) await debug.startDebugging(workspace.getWorkspaceFolder(doc.uri), { ...initial, program: doc.uri.fsPath });
  }), debug.registerDebugConfigurationProvider('kscript', {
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

async function newProject() {
  if (!workspace.isTrusted) return;
  const kind = await window.showQuickPick([
    { label: 'Application', arg: null, entry: 'main.kscript' },
    { label: 'Web application', arg: '--web', entry: 'web.kscript' },
    { label: 'HTTP API', arg: '--api', entry: 'main.kscript' },
    { label: 'Full-stack application', arg: '--fullstack', entry: 'main.kscript' },
  ], { title: 'New KScript Project' });
  if (!kind) return;
  const [parent] = await window.showOpenDialog({
    canSelectFiles: false, canSelectFolders: true, canSelectMany: false, openLabel: 'Choose Parent Folder',
  }) || [];
  if (parent?.scheme !== 'file') return;
  const name = await window.showInputBox({
    prompt: 'New project folder name',
    validateInput: value => /^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(value) ? undefined : 'Choose a simple folder name.',
  });
  if (!name || !workspace.isTrusted) return;
  const folder = vscode.Uri.joinPath(parent, name);
  try {
    await execFile(executable(), ['make', 'app', folder.fsPath, ...(kind.arg ? [kind.arg] : []), '--env', 'dev', '--json'],
      { cwd: parent.fsPath, windowsHide: true, timeout: 15000 });
  } catch (error) {
    if (!error.stdout) throw error;
    const issue = JSON.parse(error.stdout).diagnostics[0];
    throw new Error(issue.message || issue.code);
  }
  await window.showTextDocument(vscode.Uri.joinPath(folder, kind.entry));
}

async function activate(context) {
  if (!workspace.isTrusted) return;
  registerDebugger(context);
  registerCommands(vscode, context, { executable, execFile, activeFile, format });
  async function projectCommand(args, cwd) {
    if (!workspace.isTrusted) throw new Error('KScript requires a trusted workspace.');
    try {
      const { stdout } = await execFile(executable(), [...args, '--env', 'dev', '--json'],
        { cwd, windowsHide: true, timeout: 15000 });
      return JSON.parse(stdout).result;
    } catch (error) {
      if (!error.stdout) throw error;
      const issue = JSON.parse(error.stdout).diagnostics[0];
      throw new Error(issue.code === 'KS_USAGE' && args[0] === 'make'
        ? 'Install a developer CLI with kscript make support.' : issue.message || issue.code);
    }
  }
  registerHelpers(context, projectCommand);
  registerMake(context, projectCommand);
  const refreshBlocks = registerEditing(context);
  const issues = languages.createDiagnosticCollection('kscript');
  let server;
  let projectFolder;
  let checked = new WeakMap();
  let documents = new Map();
  const registrations = [];
  const output = window.createOutputChannel('KScript Language Server', { log: true });
  const status = window.createStatusBarItem(vscode.StatusBarAlignment.Right);
  status.command = 'kscript.showOutput';
  status.name = 'KScript Language Server';
  function visible() {
    const doc = window.activeTextEditor?.document;
    if (doc && languages.match(selector, doc)) status.show();
    else status.hide();
  }
  visible();
  registerTests(context, invoke, activeFile);
  const docs = registerDocs(context, executable);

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

  const lenses = new vscode.EventEmitter();
  context.subscriptions.push(issues, output, status, lenses,
    window.onDidChangeActiveTextEditor(visible),
    commands.registerCommand('kscript.newProject', newProject),
    commands.registerCommand('kscript.showOutput', () => output.show(true)),
    commands.registerCommand('kscript.restartServer', restart),
    commands.registerCommand('kscript.selectProject', () => selectProject(folder => {
      projectFolder = folder;
      return restart();
    })),
    workspace.onDidChangeWorkspaceFolders(() => {
      if (projectFolder && !selected(projectFolder)) {
        projectFolder = undefined;
        return restart();
      }
    }),
    workspace.onDidChangeConfiguration(event => {
      if (event.affectsConfiguration('kscript.server.path')) restart();
      if (event.affectsConfiguration('kscript.codeLens.enabled')) lenses.fire();
    }),
    languages.registerCodeLensProvider(selector, {
      onDidChangeCodeLenses: lenses.event,
      provideCodeLenses(doc) {
        if (!workspace.isTrusted || !workspace.getConfiguration('kscript', doc.uri).get('codeLens.enabled')) return [];
        const span = new vscode.Range(0, 0, 0, 0);
        const lens = (title, command) => new vscode.CodeLens(span, { title, command });
        if (!isTest(doc)) return [lens('$(play) Run', 'kscript.run'), lens('$(debug-alt) Debug', 'kscript.debug')];
        const cases = [lens('$(beaker) Run tests', 'kscript.runTestsInFile')];
        for (const match of doc.getText().matchAll(/^[ \t]*fn\s+(test[A-Z_]\w*)\s*\(\s*\)/gm)) {
          const at = doc.positionAt(match.index);
          cases.push(new vscode.CodeLens(new vscode.Range(at, at), {
            title: '$(beaker) Run Test', command: 'kscript.runTest', arguments: [doc.uri, match[1]],
          }));
        }
        return cases;
      },
    }),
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

  function clear() {
    docs.connect();
    registrations.splice(0).forEach(item => item.dispose());
    documents.clear();
    documents = new Map();
    checked = new WeakMap();
    issues.clear();
  }

  function failed(error) {
    server = undefined;
    clear();
    status.text = '$(warning) KScript';
    status.tooltip = 'KScript language server unavailable. Click for details.';
    output.error(error.message);
    window.showErrorMessage('KScript LSP failed. Check kscript.server.path and run KScript: Restart Language Server. ' + error.message);
  }

  async function start() {
    clear();
    const previous = server;
    server = undefined;
    await previous?.stop();
    if (!workspace.isTrusted || closing) return;
    let stopped = false;
    status.text = '$(sync~spin) KScript';
    status.tooltip = 'Starting KScript language server';
    try {
      const file = executable();
      if (!selected(projectFolder)) projectFolder = undefined;
      const folder = projectFolder;
      output.info('Starting ' + file + ' lsp --env dev' + (folder ? ' --workspace ' + folder.uri.fsPath : ''));
      const connection = client(file, publish, error => {
        if (server === connection) {
          stopped = true;
          failed(error);
        }
      }, folder);
      server = connection;
      const capabilities = await connection.start();
      const active = () => !closing && workspace.isTrusted && server === connection && folder === projectFolder;
      const project = active() && folder && await projectFiles(folder, connection, active);
      if (!active() || (folder && !project)) {
        await connection.stop();
        return;
      }
      registerProviders(selector, capabilities, connection, documents, registrations, docs, project);
      refreshBlocks();
      registrations.push(workspace.onDidOpenTextDocument(sync),
        workspace.onDidChangeTextDocument(event => { if (event.contentChanges.length) sync(event.document); }),
        workspace.onDidCloseTextDocument(close));
      workspace.textDocuments.forEach(sync);
      if (capabilities.experimental?.kscriptDocs) docs.connect(connection, documents, capabilities.semanticTokensProvider?.legend);
      output.info('Connected. ' + Object.keys(capabilities).join(', '));
      status.text = '$(check) KScript';
      status.tooltip = project ? 'KScript indexed ' + project.size + ' files in ' + folder.uri.fsPath
        : 'KScript language server ready. Click for details.';
    } catch (error) {
      if (server) await server.stop();
      if (!closing && !stopped) failed(error);
    }
  }

  let closing = false;
  let pending = Promise.resolve();
  function restart() {
    return pending = pending.then(start);
  }
  shutdown = async () => {
    closing = true;
    await pending;
    clear();
    await server?.stop();
  };
  await restart();
}

module.exports = { activate, deactivate: () => shutdown?.() };
