// The block formatter on its own: what it keeps and when it leaves a block.
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const { blockFormatter, formatText } = require(path.resolve(process.argv[2], 'fences.js'));

async function main() {
  assert.equal(await formatText('  a\n    b\n  ', async t => t.toUpperCase() + '\n'), '  A\n    B\n  ');
  assert.equal(await formatText('a\n', async () => undefined), 'a\n');

  let buffer = '', answer = text => text.toUpperCase().replace('{ID}', '{id}');
  const doc = { version: 1, uri: { toString: () => 'file:///a' }, getText: () => 'old', positionAt: n => n };
  const vscode = {
    Range: class { constructor(start, end) { Object.assign(this, { start, end }); } },
    TextEdit: { replace: (range, newText) => ({ range, newText }) },
    WorkspaceEdit: class { replace(_, __, text) { this.text = text; } },
    languages: { getLanguages: async () => ['sql'] },
    workspace: {
      isTrusted: true, getConfiguration: () => ({ get: () => undefined }),
      applyEdit: async edit => { buffer = edit.text; return true; },
      openTextDocument: async () => ({ uri: {}, getText: () => buffer, positionAt: n => n, offsetAt: n => n }),
    },
    commands: {
      executeCommand: async () => answer && [{ range: { start: 0, end: buffer.length }, newText: answer(buffer) }],
    },
  };
  const block = (language, body, holes) => {
    const text = '```' + language + '\n' + body + '```\n';
    const start = text.indexOf('\n') + 1;
    return { text, version: 1, fences: [{ language, start, end: start + body.length, length: 3, holes }] };
  };
  const format = blockFormatter(vscode);
  // The server of this test names each {word}, and not one behind a backslash.
  const holes = text => text.match(/(?<!\\)\{\w+\}/g) || [];
  const run = reply => format({
    request: async (method, params) => method === 'kscript/holes' ? { holes: holes(params.text) } : reply,
  }, doc, {});
  const [edit] = await run(block('sql', 'select {id}\n', ['{id}']));
  assert.equal(edit.newText, '```sql\nSELECT {id}\n```\n');
  assert.equal(buffer, '', 'the buffer is emptied');
  // A changed piece, no server pieces, no editor language, no formatter.
  answer = text => text.toUpperCase();
  assert.equal(await run(block('sql', 'select {id}\n', ['{id}'])), undefined);
  // An escaped piece that the formatter turns into a real one.
  answer = text => text.replace('\\{', '{');
  assert.equal(await run(block('sql', 'select \\{id}\n', [])), undefined);
  assert.equal(await run(block('sql', 'select 1\n')), undefined);
  assert.equal(await run(block('html', '<p>\n', [])), undefined);
  answer = undefined;
  assert.equal(await run(block('sql', 'select 1\n', [])), undefined);
  answer = text => text.toUpperCase();
  vscode.workspace.isTrusted = false;
  assert.equal(await run(block('sql', 'select 1\n', [])), undefined);
  console.log('KScript text block formatting checks passed');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
