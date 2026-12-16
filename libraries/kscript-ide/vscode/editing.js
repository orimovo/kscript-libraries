'use strict';

const vscode = require('vscode');
const { commentEnter } = require('./comments');
const { autoCloseChange } = require('./autoclose');

function active() {
  const editor = vscode.window.activeTextEditor;
  if (vscode.workspace.isTrusted && editor?.document.languageId === 'kscript') return editor;
}

// KScript fences can start after an assignment or a return expression.
function inHtml(text) {
  let type;
  for (const match of text.matchAll(/```([^\r\n]*)/g)) {
    type = type === undefined ? match[1].trim() : undefined;
  }
  return type === 'html';
}

async function closeTag({ document, contentChanges }) {
  const editor = active();
  if (!editor || editor.document !== document || contentChanges.length !== 1 ||
      !vscode.workspace.getConfiguration('kscript', document.uri).get('autoCloseTags', true)) return;
  const change = autoCloseChange(document, contentChanges[0]);
  if (!change || !inHtml(document.getText().slice(0, change.offset))) return;
  await editor.insertSnippet(new vscode.SnippetString('$0</' + change.name + '>'),
    document.positionAt(change.offset), { undoStopBefore: false, undoStopAfter: false });
}

function dividerLines(symbols) {
  const lines = new Set();
  for (const symbol of symbols || []) {
    if (symbol.containerName) continue;
    const line = (symbol.range ?? symbol.location?.range)?.start.line;
    if (Number.isInteger(line)) lines.add(line);
  }
  return [...lines].sort((a, b) => a - b).slice(1);
}

function registerEditing(context) {
  const { commands, window, workspace } = vscode;
  context.subscriptions.push(
    commands.registerCommand('kscript.onEnter', () => {
      const editor = active();
      if (editor && editor.selections.length === 1) return commentEnter(vscode, editor);
      return commands.executeCommand('default:type', { text: '\n' });
    }),
    commands.registerCommand('kscript.showReferences', async () => {
      const editor = active();
      if (!editor) return;
      const { uri, version } = editor.document;
      const at = editor.selection.active;
      const locations = await commands.executeCommand('vscode.executeReferenceProvider', uri, at);
      if (active() === editor && version === editor.document.version && locations) {
        return commands.executeCommand('editor.action.showReferences', uri, at, locations);
      }
    }),
    workspace.onDidChangeTextDocument(closeTag),
  );
  if (!window.createTextEditorDecorationType || !window.onDidChangeVisibleTextEditors) return () => {};
  const decoration = window.createTextEditorDecorationType({
    isWholeLine: true, borderWidth: '1px 0 0 0', borderStyle: 'solid',
    borderColor: new vscode.ThemeColor('kscript.blockDivider'),
  });
  let timer, revision = 0;
  async function refresh(editor, current) {
    const doc = editor.document;
    if (doc.languageId !== 'kscript' || !workspace.isTrusted) return;
    const version = doc.version;
    const enabled = workspace.getConfiguration('kscript', doc.uri).get('blocks.dividers', true);
    const symbols = enabled && await commands.executeCommand('vscode.executeDocumentSymbolProvider', doc.uri);
    if (revision === current && doc.version === version && !doc.isClosed) {
      editor.setDecorations(decoration, dividerLines(symbols).map(line => new vscode.Range(line, 0, line, 0)));
    }
  }
  function schedule() {
    const current = ++revision;
    clearTimeout(timer);
    timer = setTimeout(() => {
      for (const editor of window.visibleTextEditors) refresh(editor, current).catch(() => {});
    }, 250);
  }
  context.subscriptions.push(decoration,
    window.onDidChangeVisibleTextEditors(schedule),
    workspace.onDidChangeTextDocument(event => {
      if (event.document.languageId === 'kscript') schedule();
    }),
    workspace.onDidChangeConfiguration(event => {
      if (event.affectsConfiguration('kscript.blocks')) schedule();
    }),
    { dispose() { ++revision; clearTimeout(timer); } });
  return schedule;
}

module.exports = { registerEditing, closeTag, inHtml, dividerLines };
