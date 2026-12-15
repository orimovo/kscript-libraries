// Runs inside an isolated VS Code instance with the installed VSIX.
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const vscode = require('vscode');
const { commands, languages, window, workspace, tasks, debug } = vscode;

async function waitFor(find) {
  for (let n = 0; n < 150; ++n) {
    const value = await find();
    if (value) return value;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.fail('Timed out waiting for ' + find);
}

exports.run = async () => {
  const uri = vscode.Uri.joinPath(workspace.workspaceFolders[0].uri, 'active file.kscript');
  const doc = await workspace.openTextDocument(uri);
  assert.equal(doc.languageId, 'kscript');
  assert(workspace.isTrusted, 'The generated VS Code testing fixture must be trusted');
  const editor = await window.showTextDocument(doc);
  const extension = vscode.extensions.getExtension('orimovo.kscript-ide');
  await extension.activate();
  assert(extension.isActive);
  const replace = text => editor.edit(b => b.replace(
    new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length)), text));
  const problems = () => languages.getDiagnostics(uri).filter(i => i.source === 'kscript');
  const issue = await waitFor(() => problems().find(d => d.code === 'KS_FIELD'));
  assert.equal(doc.getText(issue.range), 'doman');
  const caret = issue.range.start.translate(0, 3);
  const options = await commands.executeCommand('vscode.executeCompletionItemProvider', uri, caret);
  const fix = options.items.find(i => i.label === 'domain');
  assert(fix, JSON.stringify(options));
  assert.equal(fix.insertText, 'domain');
  assert.equal(doc.getText(fix.range.replacing || fix.range), 'doman');
  await editor.edit(b => b.replace(issue.range, fix.insertText));
  await waitFor(() => !problems().length);
  await replace('echo "🧭";echo "ok"');
  const edits = await commands.executeCommand('vscode.executeFormatDocumentProvider', uri,
    { tabSize: 4, insertSpaces: true });
  await editor.edit(builder => edits.forEach(edit => builder.replace(edit.range, edit.newText)));
  assert.equal(doc.getText(), 'echo "🧭"\necho "ok"');
  assert(doc.isDirty);
  await commands.executeCommand('kscript.checkFile');
  assert(!doc.isDirty);
  assert.deepEqual(problems(), []);
  await replace('import "unknown/module" as m\necho m.value');
  await commands.executeCommand('kscript.checkFile');
  await waitFor(() => problems().find(d => d.code === 'KS_IMPORT'));
  await replace('echo "ok"');
  let result;
  const listener = tasks.onDidEndTaskProcess(e => {
    if (e.execution.task.definition.type === 'kscript') result = e;
  });
  await commands.executeCommand('kscript.run');
  await waitFor(() => result);
  listener.dispose();
  assert.equal(result.exitCode, 0);
  assert.equal(result.execution.task.execution.process, process.env.KSCRIPT_TEST_CLI);
  assert.deepEqual(result.execution.task.execution.args, [doc.uri.fsPath, '--env', 'dev']);
  assert.equal(doc.isDirty, false);
  if (process.env.KSCRIPT_TEST_DEBUG === 'yes') {
    let ended;
    const sub = debug.onDidTerminateDebugSession(session => { if (session.type === 'kscript') ended = session; });
    const initial = extension.packageJSON.contributes.debuggers[0].initialConfigurations[0];
    assert(await debug.startDebugging(workspace.workspaceFolders[0], initial));
    await waitFor(() => ended);
    assert.equal(path.resolve(ended.configuration.program), doc.uri.fsPath);
    sub.dispose();
  }
  console.log('VS Code extension host checks passed');
};
