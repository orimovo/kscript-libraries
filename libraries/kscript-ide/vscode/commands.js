// Editor workflows adapted from KScript's original commands.js and run.js.
'use strict';

const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { example, sourceIn } = require('./helpers');
const { readCatalog, pickCommand } = require('./commandPicker');

// `check` prints one line for each mistake, or one framed report for a single one.
const matchers = ['$kscript', '$kscript-single'];
const taskCommands = ['check', 'test', 'run', 'serve'];

// A task of type kscript from tasks.json. Only these commands and one path
// reach the CLI; a word that starts with `-` would be read as an option.
function taskArguments({ command, file = '.' }) {
  if (!taskCommands.includes(command) || typeof file !== 'string' || file.startsWith('-')) return;
  return [command, file, '--env', 'dev'];
}

const installGuide = 'https://github.com/orimovo/kscript-lang#install-kscript';
const local = uri => uri?.scheme === 'file' && path.isAbsolute(uri.fsPath);

// Rust canonicalizes local Windows paths with a verbatim drive prefix.
function sourcePath(file) {
  return process.platform === 'win32' ? file.replace(/^\\\\\?\\(?=[a-z]:\\)/i, '') : file;
}

async function hasManifest(dir) {
  try {
    await fs.lstat(path.join(dir, 'kscript.json'));
    return true;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    return false;
  }
}

function byteRange(vscode, doc, start, end = start) {
  const bytes = Buffer.from(doc.getText());
  const at = offset => doc.positionAt(bytes.toString('utf8', 0, offset ?? 0).length);
  return new vscode.Range(at(start), at(end));
}

function registerCommands(vscode, context, { executable, execFile, activeFile, format }) {
  const { commands, workspace, window, languages } = vscode;
  const folders = () => (workspace.workspaceFolders || []).filter(folder => local(folder.uri));
  const folderOf = uri => local(uri) ? workspace.getWorkspaceFolder(uri) : undefined;
  const current = folder => workspace.isTrusted && folders().some(f => f.uri.fsPath === folder.uri.fsPath);

  // Native errors print an absolute source path followed by a UTF-8 byte
  // offset. Terminal text is untrusted. Only navigate to local project files
  // or an already open standalone script.
  if (window.registerTerminalLinkProvider) {
    context.subscriptions.push(window.registerTerminalLinkProvider({
      provideTerminalLinks({ line }) {
        const found = /^  (.+\.kscript) \(byte (\d+)\)$/.exec(line);
        if (!workspace.isTrusted || !found || !path.isAbsolute(found[1])) return [];
        return [{ startIndex: 2, length: line.length - 2, file: sourcePath(found[1]), offset: Number(found[2]) }];
      },
      async handleTerminalLink({ file, offset }) {
        if (!workspace.isTrusted) return;
        const uri = vscode.Uri.file(file);
        const folder = folderOf(uri);
        let doc = workspace.textDocuments.find(d => local(d.uri) && d.uri.fsPath === file);
        if (!doc && folder && await sourceIn(folder, file) && current(folder)) {
          doc = await workspace.openTextDocument(uri);
        }
        if (doc && workspace.isTrusted) await window.showTextDocument(doc, { selection: byteRange(vscode, doc, offset) });
      },
    }));
  }

  async function projectFolder() {
    const active = folderOf(window.activeTextEditor?.document.uri);
    const roots = folders();
    if (!roots.length) {
      window.showInformationMessage('Open a local project folder first.');
      return;
    }
    const selected = roots.find(f => f.uri.fsPath === active?.uri.fsPath);
    if (selected || roots.length === 1) return selected || roots[0];
    const chosen = await window.showWorkspaceFolderPick({ placeHolder: 'Choose a KScript project folder' });
    if (local(chosen?.uri)) return roots.find(f => f.uri.fsPath === chosen.uri.fsPath);
  }

  async function saveFolder(folder) {
    const dirty = doc => doc.isDirty && folderOf(doc.uri)?.uri.fsPath === folder.uri.fsPath;
    for (const doc of workspace.textDocuments.filter(dirty)) {
      if (!current(folder)) return false;
      if (!await doc.save() || doc.isDirty) {
        window.showWarningMessage('Could not save ' + doc.uri.fsPath + '. KScript task cancelled.');
        return false;
      }
    }
    return current(folder) && !workspace.textDocuments.some(dirty);
  }

  function task(folder, name, args, file) {
    if (!workspace.isTrusted) return;
    const cwd = folder?.uri.fsPath || path.dirname(file);
    const execution = new vscode.ProcessExecution(executable(), args, { cwd });
    const item = new vscode.Task({ type: 'kscript', command: name, file },
      folder || vscode.TaskScope.Global, file ? 'run ' + path.basename(file) : name, 'kscript', execution, matchers);
    item.isBackground = name === 'serve';
    item.presentationOptions = {
      reveal: vscode.TaskRevealKind.Always, clear: true, focus: name === 'run', showReuseMessage: false,
    };
    return vscode.tasks.executeTask(item);
  }

  function resolved(definition, folder) {
    const args = workspace.isTrusted && local(folder?.uri) && taskArguments(definition);
    if (!args) return;
    const execution = new vscode.ProcessExecution(executable(), args, { cwd: folder.uri.fsPath });
    const item = new vscode.Task(definition, folder, definition.command + ' ' + args[1], 'kscript', execution, matchers);
    item.isBackground = definition.command === 'serve';
    return item;
  }
  if (vscode.tasks?.registerTaskProvider) {
    context.subscriptions.push(vscode.tasks.registerTaskProvider('kscript', {
      provideTasks: () => folders().map(folder => resolved({ type: 'kscript', command: 'check' }, folder)).filter(Boolean),
      resolveTask: task => resolved(task.definition, task.scope),
    }));
  }

  async function runUntitled(doc) {
    if (!vscode.tasks.onDidEndTask) return window.showWarningMessage('Save the script before running it in this editor.');
    const version = doc.version;
    const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'kscript-run-'));
    const file = path.join(dir, 'untitled.kscript');
    let listener;
    try {
      await fs.writeFile(file, doc.getText(), { flag: 'wx', mode: 0o600 });
      if (!workspace.isTrusted || doc.isClosed || doc.version !== version) return;
      // A fast program may exit before executeTask resolves. Subscribe first
      // and match only this run's private filename.
      const ended = new Promise(resolve => {
        listener = vscode.tasks.onDidEndTask(({ execution }) => {
          if (execution.task.definition.file === file) resolve();
        });
      });
      await task(undefined, 'run', [file, '--env', 'dev'], file);
      await ended;
    } finally {
      listener?.dispose();
      await fs.rm(dir, { recursive: true, force: true });
    }
  }

  async function run() {
    const active = window.activeTextEditor?.document;
    if (active?.languageId !== 'kscript') return project('run');
    if (active.uri.scheme === 'untitled') return runUntitled(active);
    const doc = await activeFile();
    if (!doc || !workspace.isTrusted || !local(doc.uri)) return;
    const file = doc.uri.fsPath;
    if (file.endsWith('.test.kscript')) return commands.executeCommand('kscript.runTestsInFile');
    await task(folderOf(doc.uri), 'run', [file, '--env', 'dev'], file);
  }

  async function newScript() {
    const uri = await window.showSaveDialog({
      filters: { KScript: ['kscript'] }, saveLabel: 'Create KScript File',
    });
    if (!workspace.isTrusted || !local(uri)) return;
    if (!uri.fsPath.endsWith('.kscript')) throw new Error('Choose a .kscript filename.');
    const greeting = example('echo');
    const text = [
      '// Your first script. Press Ctrl+F5 to run it.', greeting, '',
      '// A function takes a value and gives a result back.', example('fn'), '',
      '// A loop goes through a list. Try changing the greeting or adding an item.', example('for'), '',
    ].join('\n');
    await fs.writeFile(uri.fsPath, text, { flag: 'wx' });
    if (!workspace.isTrusted) return;
    const editor = await window.showTextDocument(uri);
    const start = greeting.indexOf('"') + 1;
    if (editor && start && vscode.Selection) {
      editor.selection = new vscode.Selection(1, start, 1, greeting.lastIndexOf('"'));
    }
    return editor?.document;
  }

  const problems = languages.createDiagnosticCollection('kscript-project');
  let checked;
  context.subscriptions.push(problems, workspace.onDidChangeTextDocument(({ document }) => {
    if (checked && folderOf(document.uri)?.uri.fsPath === checked.folder.uri.fsPath) {
      checked = undefined;
      problems.clear();
    }
  }));

  async function checkProject(folder) {
    const cwd = folder.uri.fsPath;
    problems.clear();
    const request = { folder };
    checked = request;
    let output;
    try {
      const result = await execFile(executable(), ['check', '.', '--env', 'dev', '--json'],
        { cwd, windowsHide: true, timeout: 15000 });
      output = JSON.parse(result.stdout).result;
    } catch (error) {
      if (![1, 2, 3].includes(error.code) || !error.stdout) throw error;
      output = JSON.parse(error.stdout);
    }
    if (checked !== request || !current(folder)) return;
    if (!output.diagnostics.length) return window.setStatusBarMessage('KScript project check passed', 3000);
    for (const issue of output.diagnostics) {
      const file = issue.file && path.resolve(cwd, sourcePath(issue.file));
      if (!file || !await sourceIn(folder, file)) {
        window.showErrorMessage(issue.message || issue.code);
        continue;
      }
      const uri = vscode.Uri.file(file);
      const doc = await workspace.openTextDocument(uri);
      if (checked !== request || !current(folder) || doc.isDirty) return;
      const span = byteRange(vscode, doc, issue.start, issue.end);
      if (languages.getDiagnostics(uri).some(other =>
        other.source === 'kscript' && other.code === issue.code && other.range.isEqual(span))) continue;
      const item = new vscode.Diagnostic(span, issue.message || issue.code, vscode.DiagnosticSeverity.Error);
      item.source = 'kscript';
      item.code = issue.code;
      problems.set(uri, [...(problems.get(uri) || []), item]);
    }
  }

  // The native formatter prints a single file. Reuse the document provider
  // and stage every edit before touching any buffer so one undo restores all.
  async function formatProject(folder) {
    const pattern = new vscode.RelativePattern(folder, '**/*.kscript');
    const files = await workspace.findFiles(pattern, '**/{.*,node_modules,target,vendor,libraries}/**', 513);
    if (files.length > 512) throw new Error('Open a project with at most 512 KScript files to format.');
    const edits = new vscode.WorkspaceEdit();
    const versions = new Map();
    let count = 0;
    for (const uri of files) {
      if (!current(folder)) return;
      if (!local(uri) || folderOf(uri)?.uri.fsPath !== folder.uri.fsPath
          || !await sourceIn(folder, uri.fsPath, hasManifest)) continue;
      const doc = await workspace.openTextDocument(uri);
      versions.set(doc, doc.version);
      const [change] = await format(doc, {}, {});
      if (!change || !current(folder)) return;
      const text = doc.getText();
      const eol = doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n';
      const next = change.newText.replace(/\r?\n/g, eol) + (text.endsWith('\n') && !change.newText.endsWith('\n') ? eol : '');
      if (text === next) continue;
      edits.replace(uri, change.range, next);
      count++;
    }
    if (!current(folder)) return;
    if ([...versions].some(([doc, version]) => doc.isClosed || doc.version !== version)) {
      return window.showWarningMessage('A project source changed during formatting. Please try again.');
    }
    if (count && !await workspace.applyEdit(edits)) throw new Error('Could not apply the KScript project edits.');
    window.setStatusBarMessage('KScript files formatted: ' + count, 3000);
  }

  async function project(name) {
    const folder = await projectFolder();
    if (!folder || !current(folder)) return;
    let args = ['run', '.', '--env', 'dev'];
    if (name === 'picker' || name === 'serve') {
      const catalog = name === 'picker' ? await readCatalog(executable(), folder.uri.fsPath, execFile) : undefined;
      if (!current(folder)) return;
      if (catalog?.length === 0) return window.showWarningMessage('No supported commands found in this KScript CLI.');
      const choice = await pickCommand(vscode, catalog, folder);
      if (!choice) return;
      ({ name, args } = choice);
    }
    if (!current(folder) || !await saveFolder(folder)) return;
    if (name === 'check') return checkProject(folder);
    if (name === 'fmt') return formatProject(folder);
    await task(folder, name, args);
  }

  for (const [id, action] of Object.entries({
    run, newScript,
    runCommand: () => project('picker'),
    runProject: () => project('run'),
    serve: () => project('serve'),
    check: () => project('check'),
    formatProject: () => project('fmt'),
    showSetup: () => vscode.env.openExternal(vscode.Uri.parse(installGuide)),
  })) {
    context.subscriptions.push(commands.registerCommand('kscript.' + id, () => {
      if (workspace.isTrusted) return action();
    }));
  }
}

module.exports = { registerCommands, taskArguments };
