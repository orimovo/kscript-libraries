'use strict';
const assert = require('node:assert/strict');

// Disposable project modules. Keep the aliases and hook names independent of
// installed packages so the client must follow the selected project's exports.
const schema = `export enum Mode { readOnly, editable }
export enum Kind { handle, Password }
export type Storage with [string] { oneOf: ["remote", '$1'] }
export interface Schema { name: string }
export fn block(name: string, mode: Mode = editable, storage: Storage = "remote"): Schema => {name: name}
export fn field(self: Schema, name: string, kind: Kind): Schema => self
export fn requiredPrimaryKey(self: Schema): string => ""
export fn optionalOnLazyLoad(self: Schema): string => "default"`;
const router = `export interface Routes { path: string }
export fn block(): Routes => {path: ""}
export fn group(self: Routes, prefix: string): Routes => self
export fn leaveGroup(self: Routes): Routes => self
export fn get(self: Routes, path: string): Routes => self
export fn modifyUse(self: Routes, guard: bool): Routes => self
export fn matches(self: Routes): bool => true
export fn handle(self: Routes, value: string): bool => true
export fn finish(self: Routes): bool => false`;

const policy = `export interface Policy { name: string }
export fn block(name: string): Policy => {name: name}
export fn requiredAllowed(self: Policy, verified: bool): bool => false
export fn optionalAudit(self: Policy, user: string, allowed: bool): bool => allowed`;

const imports = 'import "./schema.kscript" as model\nimport "./router.kscript" as api\nimport "./policy.kscript" as policy\n';

async function blocks(doc, replace, complete, apply) {
  const model = imports + 'model User(';
  const signedIn = imports + 'export policy SignedIn { ';
  const group = imports + 'fn home(): string => "ok"\napi { group("/🧭") { group("/v1") { ';
  async function items(marked) {
    const offset = marked.indexOf('▏');
    await replace(marked.replace('▏', ''));
    return (await complete(doc.positionAt(offset))).items;
  }
  async function expect(marked, label, previous, insert = label) {
    const options = await items(marked);
    const match = options.find(item => item.label === label);
    assert(match, marked + ' returned ' + JSON.stringify(options.map(i => i.label)));
    assert.equal(doc.getText(match.range.replacing || match.range), previous);
    assert.equal(match.insertText.value ?? match.insertText, insert);
    if (apply && typeof match.insertText !== 'string') {
      const cursor = await apply(match.insertText, match.range.replacing || match.range);
      const [before, after] = insert.split('$0');
      const code = marked.replace(previous + '▏', before + '▏' + after);
      const edited = doc.getText();
      const markedEdit = edited.slice(0, cursor) + '▏' + edited.slice(cursor);
      assert.equal(markedEdit.replaceAll('\r\n', '\n').replace(/^[ \t]+/gm, '\t'), code);
    }
    return match;
  }
  await expect(model + 'readO▏', 'readOnly', 'readO');
  const literal = await expect(model + 'readOnly, storage: ▏', '"$1"', '');
  assert.equal(typeof literal.insertText, 'string');
  await expect(model + ') { id: Pa▏', 'Password', 'Pa');
  await expect(model + ') { fn onL▏', 'onLazyLoad()', 'onL', 'onLazyLoad() {\n\t$0\n}');
  await expect(model + ') { ▏', 'fn primaryKey()', '', 'fn primaryKey() {\n\t$0\n}');
  await expect(signedIn + '▏', 'fn allowed(verified: bool)', '', 'fn allowed(verified: bool) {\n\t$0\n}');
  await expect(signedIn + 'fn au▏', 'audit(user: string, allowed: bool)', 'au',
    'audit(user: string, allowed: bool) {\n\t$0\n}');
  for (const body of [' => true', ' { return true }', ': bool => true']) {
    const item = await expect(signedIn + 'fn al▏' + body, 'allowed(verified: bool)', 'al');
    assert.equal(typeof item.insertText, 'string');
  }
  await expect(group + 'ge▏ } } }', 'get()', 'ge', 'get($0)');
  await expect(group + 'ge▏("/home", home) } } }', 'get', 'ge');
  await expect(group + 'get("/home", home)->u▏', 'use()', 'u', 'use($0)');
  for (const source of [group + 'get("/") { gr▏', group + 'group("/")->u▏', group + 'leave▏']) {
    assert(!(await items(source)).some(i => ['group()', 'use()', 'leaveGroup()'].includes(i.label)), source);
  }
  console.log('KScript library block completions passed');
}

module.exports = { schema, router, policy, imports, blocks };
