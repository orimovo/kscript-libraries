'use strict';
const vscode = require('vscode');
const { workspace, commands, window } = vscode;
const pattern = '**/*.test.kscript';
const isTest = doc => doc.uri.scheme === 'file' && doc.uri.fsPath.endsWith('.test.kscript');

// The single tests of a file. The language server answers for an open file; a
// closed one is read for the same names, without running anything.
async function casesOf(uri, ask) {
  const known = await ask?.(uri).catch(() => undefined);
  if (known) return known.map(c => ({ name: c.name, line: c.range.start.line }));
  const text = Buffer.from(await workspace.fs.readFile(uri)).toString('utf8');
  return [...text.matchAll(/^[ \t]*(?:export[ \t]+)?fn[ \t]+(test[A-Z_]\w*)[ \t]*\([ \t]*\)/gm)]
    .map(m => ({ name: m[1], line: text.slice(0, m.index).split('\n').length - 1 }));
}

function registerTests(context, invoke, activeFile, ask) {
  const controller = vscode.tests.createTestController('kscript', 'KScript');

  function add(uri) {
    const key = uri.toString();
    let item = controller.items.get(key);
    if (!item) {
      item = controller.createTestItem(key, workspace.asRelativePath(uri), uri);
      item.canResolveChildren = true;
      controller.items.add(item);
    }
    return item;
  }

  // Discover filenames without evaluating scripts or invoking the CLI.
  async function discover() {
    if (!workspace.isTrusted) return [];
    const files = await workspace.findFiles(pattern, '**/{.*,node_modules,target}/**');
    const items = files.filter(uri => uri.scheme === 'file').map(add);
    // Items that are still there keep the tests listed under them.
    controller.items.replace(items);
    return items;
  }
  async function resolve(file) {
    if (!workspace.isTrusted || !file.children) return;
    let found;
    try { found = await casesOf(file.uri, ask); } catch { return; }
    file.children.replace(found.map(({ name, line }) => {
      const item = controller.createTestItem(file.id + '#' + name, name, file.uri);
      item.range = new vscode.Range(line, 0, line, 0);
      return item;
    }));
  }
  controller.refreshHandler = async () => {
    for (const file of await discover()) await resolve(file);
  };
  controller.resolveHandler = async item => {
    if (!item) await discover();
    else if (!item.id.includes('#')) await resolve(item);
  };

  // `only` is the single test to run, or nothing for the whole file.
  async function runFile(run, file, signal, only, excluded) {
    const doc = workspace.textDocuments.find(d => d.uri.toString() === file.id);
    if (doc?.isDirty && (!(await doc.save()) || doc.isDirty)) throw new Error('Save the test file first.');
    const item = only ? file.children?.get(file.id + '#' + only) || file : file;
    if (signal.aborted) return run.skipped(item);
    const report = await invoke('test', file.uri.fsPath, file, signal, only);
    if (!report.cases?.length) throw new Error(report.diagnostics?.[0]?.code || 'Invalid test report.');
    const errors = [];
    for (const result of report.cases) {
      const child = file.children?.get(file.id + '#' + result.name);
      if (excluded?.includes(child)) continue;
      const line = (result.passed ? 'PASS ' : 'FAIL ') + result.name + '\n' + (result.output || '');
      run.appendOutput(line.replace(/\r?\n/g, '\r\n'), undefined, child || file);
      let message;
      if (!result.passed) {
        const d = result.diagnostic;
        message = new vscode.TestMessage([result.name, d?.code, d?.message].filter(Boolean).join(' — '));
        if (d?.span) {
          const at = new vscode.Position(Math.max(0, d.span.line - 1), Math.max(0, d.span.column - 1));
          message.location = new vscode.Location(d.file ? vscode.Uri.file(d.file) : file.uri, at);
        }
        errors.push(message);
      }
      if (child) {
        if (message) run.failed(child, [message]);
        else run.passed(child);
      }
    }
    if (only && item !== file) return;
    if (errors.length) run.failed(file, errors);
    else run.passed(file);
  }

  async function runTests(request, token) {
    if (!workspace.isTrusted || token?.isCancellationRequested) return;
    const items = request.include || await discover();
    if (!items.length) return window.showInformationMessage('No KScript test files found.');
    const run = controller.createTestRun(request);
    const abort = new AbortController();
    const cancel = () => abort.abort();
    const listeners = [run.token.onCancellationRequested(cancel), token?.onCancellationRequested(cancel)];
    try {
      for (const item of items) {
        if (request.exclude?.includes(item)) continue;
        const [key, only] = item.id.split(/#(?=test[A-Z_]\w*$)/);
        const file = only ? controller.items.get(key) : item;
        if (!file) continue;
        if (abort.signal.aborted || token?.isCancellationRequested) {
          run.skipped(item);
          continue;
        }
        run.started(item);
        try {
          if (!only) await resolve(file);
          await runFile(run, file, abort.signal, only, request.exclude);
        } catch (error) {
          if (abort.signal.aborted) run.skipped(item);
          else run.errored(item, new vscode.TestMessage(error.message));
        }
      }
    } finally {
      listeners.forEach(listener => listener?.dispose());
      run.end();
    }
  }

  // The list of a file follows what is saved.
  const changed = uri => {
    const item = controller.items.get(uri.toString());
    if (item?.children?.size) return resolve(item);
  };

  const watcher = workspace.createFileSystemWatcher(pattern);
  context.subscriptions.push(controller, watcher,
    watcher.onDidCreate(() => controller.refreshHandler()),
    watcher.onDidChange(changed),
    watcher.onDidDelete(uri => controller.items.delete(uri.toString())),
    controller.createRunProfile('Run KScript Tests', vscode.TestRunProfileKind.Run, runTests, true),
    commands.registerCommand('kscript.runTest', async (uri, name) => {
      const doc = await activeFile();
      if (doc && isTest(doc) && uri?.toString() === doc.uri.toString() && /^test[A-Z_]\w*$/.test(name)) {
        const file = add(doc.uri);
        await resolve(file);
        const item = file.children?.get(file.id + '#' + name);
        if (item) await runTests(new vscode.TestRunRequest([item]));
      }
    }),
    commands.registerCommand('kscript.runTests', () => runTests(new vscode.TestRunRequest())),
    commands.registerCommand('kscript.runTestsInFile', async () => {
      const doc = await activeFile();
      if (doc && isTest(doc)) await runTests(new vscode.TestRunRequest([add(doc.uri)]));
    }));
}

module.exports = { casesOf, isTest, registerTests };
