'use strict';
const vscode = require('vscode');
const { workspace, commands, window } = vscode;
const pattern = '**/*.test.kscript';
const isTest = doc => doc.uri.scheme === 'file' && doc.uri.fsPath.endsWith('.test.kscript');

function registerTests(context, invoke, activeFile) {
  const controller = vscode.tests.createTestController('kscript', 'KScript');

  function add(uri) {
    const key = uri.toString();
    let item = controller.items.get(key);
    if (!item) {
      item = controller.createTestItem(key, workspace.asRelativePath(uri), uri);
      controller.items.add(item);
    }
    return item;
  }

  // Discover filenames without evaluating scripts or invoking the CLI.
  async function discover() {
    if (!workspace.isTrusted) return [];
    const files = await workspace.findFiles(pattern, '**/{.*,node_modules,target}/**');
    const items = files.filter(uri => uri.scheme === 'file').map(add);
    controller.items.replace(items);
    return items;
  }
  controller.resolveHandler = controller.refreshHandler = async () => { await discover(); };

  async function runFile(run, item, signal, filter) {
    const doc = workspace.textDocuments.find(d => d.uri.toString() === item.id);
    if (doc?.isDirty && (!(await doc.save()) || doc.isDirty)) throw new Error('Save the test file first.');
    if (signal.aborted) return run.skipped(item);
    const report = await invoke('test', item.uri.fsPath, item, signal, filter);
    if (!report.cases?.length) throw new Error(report.diagnostics?.[0]?.code || 'Invalid test report.');
    const errors = [];
    for (const result of report.cases) {
      const line = (result.passed ? 'PASS ' : 'FAIL ') + result.name + '\n' + (result.output || '');
      run.appendOutput(line.replace(/\r?\n/g, '\r\n'), undefined, item);
      if (!result.passed) {
        const d = result.diagnostic;
        errors.push(new vscode.TestMessage([result.name, d?.code, d?.message].filter(Boolean).join(' — ')));
      }
    }
    if (errors.length) run.failed(item, errors);
    else run.passed(item);
  }

  async function runTests(request, token, filter) {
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
        if (abort.signal.aborted || token?.isCancellationRequested) {
          run.skipped(item);
          continue;
        }
        run.started(item);
        try {
          await runFile(run, item, abort.signal, filter);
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

  const watcher = workspace.createFileSystemWatcher(pattern);
  context.subscriptions.push(controller, watcher,
    watcher.onDidCreate(() => controller.refreshHandler()),
    watcher.onDidDelete(uri => controller.items.delete(uri.toString())),
    controller.createRunProfile('Run KScript Tests', vscode.TestRunProfileKind.Run, runTests, true),
    commands.registerCommand('kscript.runTest', async (uri, name) => {
      const doc = await activeFile();
      if (doc && isTest(doc) && uri?.toString() === doc.uri.toString() && /^test[A-Z_]\w*$/.test(name)) {
        await runTests(new vscode.TestRunRequest([add(doc.uri)]), undefined, name);
      }
    }),
    commands.registerCommand('kscript.runTests', () => runTests(new vscode.TestRunRequest())),
    commands.registerCommand('kscript.runTestsInFile', async () => {
      const doc = await activeFile();
      if (doc && isTest(doc)) await runTests(new vscode.TestRunRequest([add(doc.uri)]));
    }));
}

module.exports = { isTest, registerTests };
