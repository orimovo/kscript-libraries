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
  let editor = await window.showTextDocument(doc);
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
  const lenses = await commands.executeCommand('vscode.executeCodeLensProvider', uri);
  assert(lenses.some(l => l.command.command === 'kscript.run'));
  assert(lenses.some(l => l.command.command === 'kscript.debug'));
  if (process.env.KSCRIPT_TEST_EDITOR === 'yes') {
    assert.equal(fix.kind, vscode.CompletionItemKind.Property);
    assert.match(fix.detail, /domain/);
    await replace('type Count with [int] { min: 0 }\n/// Doubles a count.\nfn double(value: Count): int {\n    return value * 2\n}\nlet count: Count = 3\nlet result = double(count)\necho result');
    await commands.executeCommand('kscript.restartServer');
    const at = new vscode.Position(6, 15);
    const call = (method, ...params) => commands.executeCommand('vscode.' + method, uri, ...params);
    const [target] = await waitFor(async () => {
      const locations = await call('executeDefinitionProvider', at);
      return locations?.length ? locations : undefined;
    });
    assert.equal(doc.getText(target.range), 'double');
    const [type] = await call('executeTypeDefinitionProvider', new vscode.Position(6, 22));
    assert.equal(doc.getText(type.range), 'Count');
    const [hover] = await call('executeHoverProvider', at);
    assert.match(hover.contents[0].value.replaceAll('&nbsp;', ' '), /Doubles a count/);
    assert.equal((await call('executeReferenceProvider', at)).length, 2);
    assert.equal((await call('executeDocumentHighlights', at)).length, 2);
    const help = await call('executeSignatureHelpProvider', new vscode.Position(6, 20));
    assert.match(help.signatures[0].label, /double/);
    const symbols = await call('executeDocumentSymbolProvider');
    assert(symbols.some(s => s.name === 'double' && s.kind === vscode.SymbolKind.Function));
    const global = await commands.executeCommand('vscode.executeWorkspaceSymbolProvider', 'doubl');
    assert(global.some(s => s.name === 'double'));
    const changes = await call('executeDocumentRenameProvider', at, 'twice');
    assert.equal(changes.get(uri).length, 2);
    assert(changes.get(uri).every(edit => edit.newText === 'twice' && doc.getText(edit.range) === 'double'));
    const hints = await call('executeInlayHintProvider', new vscode.Range(0, 0, 7, 11));
    assert(hints.some(h => h.label === 'value:'));
    const semantic = await call('provideDocumentSemanticTokens');
    assert(semantic.data.length);
    const refs = await call('executeCodeLensProvider');
    assert(refs.some(l => l.command.title === '1 reference'));
    await commands.executeCommand('kscript.openDocs');
    await commands.executeCommand('kscript.pinDocs');
    await commands.executeCommand('kscript.pinDocs');
    editor = await window.showTextDocument(doc);
    await replace('let n = 1\nn = 2');
    const issue = await waitFor(() => problems().find(d => d.code === 'KS_IMMUTABLE'));
    const actions = await call('executeCodeActionProvider', issue.range, 'quickfix');
    assert(actions.some(a => a.edit?.get(uri)?.[0].newText === 'var'));
    await replace('import "./module.kscript" as m\necho m.value');
    const links = await call('executeLinkProvider');
    assert(links.some(l => l.target.fsPath.endsWith('module.kscript')));
    const root = workspace.workspaceFolders[0].uri;
    const oldFile = vscode.Uri.joinPath(root, 'module.kscript');
    await workspace.fs.writeFile(oldFile, Buffer.from('export fn value(): int => 1'));
    const rename = new vscode.WorkspaceEdit();
    rename.renameFile(oldFile, vscode.Uri.joinPath(root, 'changed.kscript'));
    assert(await workspace.applyEdit(rename));
    await waitFor(() => doc.getText().includes('"./changed.kscript"'));
    await replace("echo '🧭'; assert(true)");
    const forbidden = await waitFor(() => problems().find(d => d.code === 'KS_TEST_ONLY'));
    assert.equal(doc.getText(forbidden.range), 'assert(true)');
    await replace('ass');
    const ordinary = await call('executeCompletionItemProvider', new vscode.Position(0, 3));
    assert(!ordinary.items.some(item => /^assert(\(\))?$/.test(item.label)));
    const testFile = vscode.Uri.joinPath(root, 'math.test.kscript');
    await workspace.fs.writeFile(testFile, Buffer.from('fn testMath() { assert(true) }'));
    await window.showTextDocument(testFile);
    const checks = await waitFor(async () => {
      const list = await commands.executeCommand('vscode.executeCompletionItemProvider', testFile, new vscode.Position(0, 19));
      return list.items.find(item => item.label === 'assert');
    });
    assert.match(checks.detail, /assert\(condition: bool\)/);
    const tests = await commands.executeCommand('vscode.executeCodeLensProvider', testFile);
    assert(tests.some(l => l.command.command === 'kscript.runTestsInFile'));
    await commands.executeCommand('kscript.runTestsInFile');
    editor = await window.showTextDocument(doc);
    const { schema, router, policy, imports, blocks } = require('./blocks');
    await workspace.fs.writeFile(vscode.Uri.joinPath(root, 'schema.kscript'), Buffer.from(schema));
    await workspace.fs.writeFile(vscode.Uri.joinPath(root, 'router.kscript'), Buffer.from(router));
    await workspace.fs.writeFile(vscode.Uri.joinPath(root, 'policy.kscript'), Buffer.from(policy));
    await replace(imports);
    assert(await doc.save());
    // Select the single disposable workspace using the extension's normal picker.
    const selection = commands.executeCommand('kscript.selectProject');
    await new Promise(resolve => setTimeout(resolve, 300));
    await commands.executeCommand('workbench.action.acceptSelectedQuickOpenItem');
    await selection;
    await blocks(doc, replace, pos => call('executeCompletionItemProvider', pos), async (snippet, range) => {
      assert(await editor.insertSnippet(snippet, range));
      return doc.offsetAt(editor.selection.active);
    });
    await replace(imports + 'api Named() { get("/") { return "ok" } }');
    await commands.executeCommand('kscript.checkFile');
    const named = await waitFor(() => problems().find(d => d.code === 'KS_SIGNATURE'));
    assert.equal(doc.getText(named.range), 'Named');
    await replace(imports + 'export policy SignedIn { fn audit(user: string, allowed: bool) => allowed }');
    await commands.executeCommand('kscript.checkFile');
    await waitFor(() => problems().find(d => /Missing required block method allowed/.test(d.message)));
    const policies = 'import "./policy.kscript" as policy\nexport policy SignedIn { fn allowed(verified: bool): bool => verified }';
    await workspace.fs.writeFile(vscode.Uri.joinPath(root, 'policies.kscript'), Buffer.from(policies));
    await replace('import "./policy.kscript" as policy\nimport "./policies.kscript" as policies\nlet guard = policies.SignedIn()\necho guard->allowed(true)');
    await commands.executeCommand('kscript.checkFile');
    assert.deepEqual(problems(), []);
    console.log('KScript live provider checks passed');
  }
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
