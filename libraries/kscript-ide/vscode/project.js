// A person who trusts a window lets the server read its folders, or chooses
// one of them. No document, server reply or workspace setting names another.
'use strict';
const vscode = require('vscode');
const { workspace, window } = vscode;
const path = require('node:path');
const fs = require('node:fs/promises');
const { createHash } = require('node:crypto');
const { sourceIn } = require('./helpers');
const MAX_FOLDERS = 8;

function selected(folder) {
  const uri = folder?.uri;
  return workspace.isTrusted && uri?.scheme === 'file' && !uri.authority && !uri.query && !uri.fragment &&
    path.isAbsolute(uri.fsPath) && path.resolve(uri.fsPath) === uri.fsPath &&
    workspace.workspaceFolders?.some(f => f.uri.toString() === uri.toString());
}

// The folders of the window, unless the person turned that off in the user
// settings. A setting of the workspace itself does not count.
function folders() {
  if (workspace.getConfiguration('kscript').get('project.auto') === false) return [];
  return (workspace.workspaceFolders || []).filter(selected).slice(0, MAX_FOLDERS);
}

async function selectProject(change) {
  if (!workspace.isTrusted) return;
  const items = (workspace.workspaceFolders || []).filter(selected).map(folder =>
    ({ label: folder.name || folder.uri.fsPath, description: folder.uri.fsPath, folder }));
  items.push({ label: 'Open files only', description: 'Stop reading closed files' });
  const choice = await window.showQuickPick(items, { title: 'Let the editor read a project for this session' });
  if (workspace.isTrusted && items.includes(choice) && (!choice.folder || selected(choice.folder))) {
    await change(choice.folder ? [choice.folder] : []);
  }
}

// The granted folder that a file of the server is in.
function folderOf(granted, key) {
  if (!key.startsWith('file:///')) return;
  const uri = vscode.Uri.parse(key, true);
  if (uri.scheme !== 'file' || uri.authority || uri.query || uri.fragment || !uri.fsPath.endsWith('.kscript')) return;
  const folder = granted.find(({ uri: root }) => {
    const relative = path.relative(root.fsPath, uri.fsPath);
    return relative && !path.isAbsolute(relative) && relative.split(path.sep)[0] !== '..';
  });
  return folder && { uri, folder };
}

async function projectFiles(granted, server, active) {
  let files = new Map();
  let reading;
  let stale = false;
  const current = () => active() && granted.every(selected);

  async function read() {
    stale = false;
    const index = await server.request('kscript/workspaceFiles', {});
    if (!current()) return;
    const entries = Object.entries(index);
    // Eight projects of at most 512 files each.
    if (entries.length > 4096) throw new Error('Project index is too large.');
    const found = new Map();
    for (const [key, digest] of entries) {
      const file = folderOf(granted, key);
      const name = file?.uri.toString();
      if (!file || !/^[a-f0-9]{64}$/.test(digest) || found.has(name)) throw new Error('Invalid project index.');
      found.set(name, { ...file, digest });
      server.mapUri(key, name);
    }
    files = found;
  }

  // An edit or a change on disk can bring in another file. Ask only when a
  // person then uses the index.
  async function fresh() {
    while (reading || (stale && current())) await (reading ||= read().finally(() => { reading = undefined; }));
  }
  await read();
  if (!current()) return;

  // Recheck linked paths and closed-file bytes before returning an edit. The
  // stationary-tree assumption is the same as for the native resolver.
  async function target(key, checkText = false) {
    const file = files.get(key);
    if (!file || !current()) return;
    const root = file.folder.uri.fsPath;
    const ancestors = [];
    for (let dir = root; path.dirname(dir) !== dir; dir = path.dirname(dir)) ancestors.push(dir);
    for (const dir of ancestors.reverse()) {
      if (!current() || !(await fs.lstat(dir)).isDirectory()) return;
    }
    if (!current() || !(await sourceIn(file.folder, file.uri.fsPath))) return;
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
  return { current, fresh, has: key => files.has(key), checked,
    changed() { stale = true; },
    target: async key => (await checked(key, false))?.uri, size: files.size };
}

// Tells the server which files of its folders changed on disk.
function watchFiles(granted, patterns, send) {
  const changes = new Map();
  let timer;
  function flush() {
    timer = undefined;
    const all = [...changes].map(([uri, type]) => ({ uri, type }));
    changes.clear();
    while (all.length) send({ changes: all.splice(0, 500) });
  }
  const seen = type => uri => {
    changes.set(uri.toString(), type);
    timer ??= setTimeout(flush, 50);
  };
  const watchers = granted.flatMap(folder => patterns.map(pattern => {
    const watcher = workspace.createFileSystemWatcher(new vscode.RelativePattern(folder, pattern));
    watcher.onDidCreate(seen(1));
    watcher.onDidChange(seen(2));
    watcher.onDidDelete(seen(3));
    return watcher;
  }));
  return { dispose() {
    clearTimeout(timer);
    watchers.forEach(watcher => watcher.dispose());
  } };
}

module.exports = { folders, folderOf, selectProject, selected, projectFiles, watchFiles };
