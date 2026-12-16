// A project is a session grant selected by a person in a trusted window.
// No document, server reply or workspace setting can nominate a directory.
'use strict';
const vscode = require('vscode');
const { workspace, window } = vscode;
const path = require('node:path');
const fs = require('node:fs/promises');
const { createHash } = require('node:crypto');
const { sourceIn } = require('./helpers');

function selected(folder) {
  const uri = folder?.uri;
  return workspace.isTrusted && uri?.scheme === 'file' && !uri.authority && !uri.query && !uri.fragment &&
    path.isAbsolute(uri.fsPath) && path.resolve(uri.fsPath) === uri.fsPath &&
    workspace.workspaceFolders?.some(f => f.uri.toString() === uri.toString());
}

async function selectProject(change) {
  if (!workspace.isTrusted) return;
  const items = (workspace.workspaceFolders || []).filter(selected).map(folder =>
    ({ label: folder.name || folder.uri.fsPath, description: folder.uri.fsPath, folder }));
  items.push({ label: 'Open files only', description: 'Stop indexing closed files' });
  const choice = await window.showQuickPick(items, { title: 'Allow read-only project indexing for this session' });
  if (workspace.isTrusted && items.includes(choice) && (!choice.folder || selected(choice.folder))) {
    await change(choice.folder);
  }
}

async function projectFiles(folder, server, active) {
  const files = new Map();
  const current = () => active() && selected(folder);
  const index = await server.request('kscript/workspaceFiles', {});
  if (!current()) return;
  const entries = Object.entries(index);
  if (entries.length > 512) throw new Error('Project index is too large.');
  for (const [key, digest] of entries) {
    const uri = vscode.Uri.parse(key, true);
    const relative = path.relative(folder.uri.fsPath, uri.fsPath);
    if (uri.scheme !== 'file' || uri.authority || uri.query || uri.fragment ||
        !key.startsWith('file:///') || !relative.endsWith('.kscript') || path.isAbsolute(relative) ||
        relative.split(path.sep)[0] === '..' || !/^[a-f0-9]{64}$/.test(digest) || files.has(uri.toString())) {
      throw new Error('Invalid project index.');
    }
    files.set(uri.toString(), { uri, digest });
    server.mapUri(key, uri.toString());
  }

  // Recheck linked paths and closed-file bytes before returning an edit. The
  // stationary-tree assumption is the same as for the native resolver.
  async function target(key, checkText = false) {
    const file = files.get(key);
    if (!file || !current()) return;
    const root = folder.uri.fsPath;
    const ancestors = [];
    for (let dir = root; path.dirname(dir) !== dir; dir = path.dirname(dir)) ancestors.push(dir);
    for (const dir of ancestors.reverse()) {
      if (!current() || !(await fs.lstat(dir)).isDirectory()) return;
    }
    if (!current() || !(await sourceIn(folder, file.uri.fsPath))) return;
    const stat = await fs.lstat(file.uri.fsPath);
    // A matching digest cannot distinguish a hard link to another document.
    if (!current() || !stat.isFile() || stat.nlink !== 1) return;
    let text;
    if (checkText) {
      if (stat.size > 1024 * 1024) return;
      const bytes = await fs.readFile(file.uri.fsPath);
      if (createHash('sha256').update(bytes).digest('hex') !== file.digest) return;
      text = bytes.toString('utf8');
    }
    if (current()) return { uri: file.uri, text };
  }

  const checked = (key, checkText) => target(key, checkText).catch(() => undefined);
  return { current, has: key => files.has(key), checked,
    target: async key => (await checked(key, false))?.uri, size: files.size };
}

module.exports = { selected, selectProject, projectFiles };
