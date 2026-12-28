// Formats the text blocks of a script with the formatter that the editor
// already has for each block's language. KScript ships none. The language
// server names what must come back unchanged; otherwise a block stays as typed.
'use strict';

// Fence name to editor language. A language the editor lacks is left alone.
const languageIds = {
  html: 'html', css: 'css', scss: 'scss', sql: 'sql', json: 'json', jsonc: 'jsonc', yaml: 'yaml', yml: 'yaml',
  md: 'markdown', markdown: 'markdown', xml: 'xml', js: 'javascript', javascript: 'javascript',
  ts: 'typescript', typescript: 'typescript',
};

/** The block's text set back into the indentation and line ends it had. */
async function formatText(body, format) {
  const tail = /\r?\n[ \t]*$|$/.exec(body)[0];
  const lines = body.slice(0, body.length - tail.length).split('\n');
  const indents = lines.filter(l => l.trim()).map(l => /^[ \t]*/.exec(l)[0]);
  if (!indents.length) return body;
  let indent = indents[0];
  while (!indents.every(i => i.startsWith(indent))) indent = indent.slice(0, -1);
  const out = await format(lines.map(l => l.slice(indent.length)).join('\n'));
  if (typeof out !== 'string') return body;
  return out.replace(/\r\n/g, '\n').replace(/\s+$/, '').split('\n').map(l => l && indent + l).join('\n') + tail;
}

function blockFormatter(vscode) {
  const { workspace, commands, languages } = vscode;
  // One untitled buffer for each language, emptied after use so that nothing
  // is left to save.
  const buffers = new Map();
  let queue = Promise.resolve();

  async function write(buffer, text) {
    const edit = new vscode.WorkspaceEdit();
    edit.replace(buffer.uri, new vscode.Range(buffer.positionAt(0), buffer.positionAt(buffer.getText().length)), text);
    if (!await workspace.applyEdit(edit)) throw new Error('Could not prepare a text block.');
  }

  async function run(language, text) {
    let buffer = buffers.get(language);
    if (!buffer || buffer.isClosed) {
      buffer = await workspace.openTextDocument({ language, content: '' });
      buffers.set(language, buffer);
    }
    await write(buffer, text);
    try {
      const config = workspace.getConfiguration('editor', { languageId: language });
      const edits = await commands.executeCommand('vscode.executeFormatDocumentProvider', buffer.uri,
        { tabSize: Number(config.get('tabSize')) || 4, insertSpaces: config.get('insertSpaces') !== false });
      if (!edits?.length) return;
      const source = buffer.getText();
      return edits.map(e => [buffer.offsetAt(e.range.start), buffer.offsetAt(e.range.end), e.newText])
        .sort((a, b) => b[0] - a[0] || b[1] - a[1])
        .reduce((out, [start, end, add]) => out.slice(0, start) + add + out.slice(end), source);
    } finally {
      await write(buffer, '');
    }
  }

  const formatter = language => text => {
    const next = queue.then(() => run(language, text));
    queue = next.catch(() => {});
    return next;
  };

  // The whole script with its blocks formatted, or undefined when there is no
  // block that changes, so the ordinary formatter answers.
  return async function format(server, doc, token) {
    if (!workspace.isTrusted || token?.isCancellationRequested) return;
    const version = doc.version;
    const reply = await server.request('kscript/formatWithFences',
      { textDocument: { uri: doc.uri.toString() }, position: { line: 0, character: 0 } });
    if (!reply?.fences?.length || reply.version !== version) return;
    const known = new Set(await languages.getLanguages());
    let text = reply.text;
    let changed = false;
    for (const fence of [...reply.fences].reverse()) {
      const language = languageIds[String(fence.language).toLowerCase()];
      // An older server names no pieces to keep, so its blocks stay as typed.
      if (!language || !known.has(language) || !Array.isArray(fence.holes)) continue;
      const body = text.slice(fence.start, fence.end);
      let next;
      try {
        next = await formatText(body, formatter(language));
      } catch {
        continue;
      }
      if (next === body || next.includes('`'.repeat(fence.length || 3))) continue;
      // The server reads the new text as it read the old one. A piece that is
      // gone, moved or new leaves the block as typed.
      let now;
      try {
        now = (await server.request('kscript/holes',
          { textDocument: { uri: doc.uri.toString() }, language: fence.language, text: next }))?.holes;
      } catch {
        continue;
      }
      if (!Array.isArray(now) || JSON.stringify(now) !== JSON.stringify(fence.holes)) continue;
      text = text.slice(0, fence.start) + next + text.slice(fence.end);
      changed = true;
    }
    if (!changed || !workspace.isTrusted || doc.version !== version || doc.isClosed || token?.isCancellationRequested) return;
    const all = new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length));
    return [vscode.TextEdit.replace(all, text)];
  };
}

module.exports = { blockFormatter, formatText };
