// .ks.css and .ks.scss files. A language server that says it reads them answers;
// otherwise completion and hover come from the editor's own CSS and SCSS help.
'use strict';
const vscode = require('vscode');
const { completion, range } = require('./providers');
const { commands, languages, workspace } = vscode;

const selector = [{ language: 'kscript-css', scheme: 'file' }, { language: 'kscript-scss', scheme: 'file' }];
const SCHEME = 'kscript-style';

// A `{$name}` slot is no CSS. A word of the same length keeps every place.
const plain = text => text.replace(/\{\$[\w.]+\}/g, slot => 'x'.repeat(slot.length));

/** `server(doc)` gives the connection that serves this stylesheet, if one does. */
function registerStylesheets(context, server) {
  const shadows = new Map();
  context.subscriptions.push(workspace.registerTextDocumentContentProvider(SCHEME, {
    provideTextDocumentContent: uri => shadows.get(uri.toString()) || '',
  }));

  // A read-only copy that the editor's CSS or SCSS service answers for. The
  // version in the name keeps an older copy from answering.
  async function forward(doc, ask) {
    if (!workspace.isTrusted) return;
    const kind = doc.languageId === 'kscript-scss' ? 'scss' : 'css';
    const uri = vscode.Uri.parse(SCHEME + '://' + kind + '/' + encodeURIComponent(doc.uri.toString()) + '/'
      + doc.version + '.' + kind);
    shadows.set(uri.toString(), plain(doc.getText()));
    try {
      await workspace.openTextDocument(uri);
      return await ask(uri);
    } finally {
      shadows.delete(uri.toString());
    }
  }

  async function request(connection, method, doc, at) {
    const version = doc.version;
    const reply = await connection.request('textDocument/' + method,
      { textDocument: { uri: doc.uri.toString() }, position: { line: at.line, character: at.character } });
    if (workspace.isTrusted && doc.version === version) return reply ?? undefined;
  }

  context.subscriptions.push(
    languages.registerCompletionItemProvider(selector, {
      async provideCompletionItems(doc, at) {
        const connection = server(doc);
        if (connection) {
          const reply = await request(connection, 'completion', doc, at);
          return reply && new vscode.CompletionList(reply.items.map(value => completion(value, doc)), reply.isIncomplete);
        }
        return forward(doc, uri => commands.executeCommand('vscode.executeCompletionItemProvider', uri, at));
      },
    }, ':', '-', '@'),
    languages.registerHoverProvider(selector, {
      async provideHover(doc, at) {
        const connection = server(doc);
        if (connection) {
          const reply = await request(connection, 'hover', doc, at);
          const text = typeof reply?.contents === 'string' ? reply.contents : reply?.contents?.value;
          return text ? new vscode.Hover(new vscode.MarkdownString().appendText(text),
            reply.range && range(reply.range)) : undefined;
        }
        const hovers = await forward(doc, uri => commands.executeCommand('vscode.executeHoverProvider', uri, at));
        return hovers?.[0];
      },
    }));
}

module.exports = { plain, registerStylesheets, selector };
