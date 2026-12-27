// .ks.css and .ks.scss files. Completion and hover come from the editor's own
// CSS and SCSS help. A language server that says so also checks them.
'use strict';
const vscode = require('vscode');
const { commands, languages, workspace } = vscode;

const selector = [{ language: 'kscript-css', scheme: 'file' }, { language: 'kscript-scss', scheme: 'file' }];
const SCHEME = 'kscript-style';

/** Whether a server that checks stylesheets is told about this document. */
const checkable = doc => selector.some(s => s.language === doc.languageId)
  && (doc.uri.scheme === 'file' || doc.uri.scheme === 'untitled');

// A `{$name}` slot is no CSS. A word of the same length keeps every place.
const plain = text => text.replace(/\{\$[\w.]+\}/g, slot => 'x'.repeat(slot.length));

function registerStylesheets(context) {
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

  context.subscriptions.push(
    languages.registerCompletionItemProvider(selector, {
      provideCompletionItems: (doc, at) =>
        forward(doc, uri => commands.executeCommand('vscode.executeCompletionItemProvider', uri, at)),
    }, ':', '-', '@'),
    languages.registerHoverProvider(selector, {
      async provideHover(doc, at) {
        const hovers = await forward(doc, uri => commands.executeCommand('vscode.executeHoverProvider', uri, at));
        return hovers?.[0];
      },
    }));
}

module.exports = { checkable, plain, registerStylesheets, selector };
