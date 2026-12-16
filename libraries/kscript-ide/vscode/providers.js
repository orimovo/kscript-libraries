// Convert replies for the current buffer to VS Code values. The server has
// no access to other files or commands, even through edits or documentation.
'use strict';
const vscode = require('vscode');
const { statements, sourceIn } = require('./helpers');
const path = require('node:path');
const { languages, workspace } = vscode;
const position = p => new vscode.Position(p.line, p.character);
const range = r => new vscode.Range(position(r.start), position(r.end));
const point = p => ({ line: p.line, character: p.character });
const text = value => typeof value === 'string' ? value : value?.value;
const list = value => Array.isArray(value) ? value : [value];

// CompletionItemKind is ordered differently in LSP and VS Code.
const kinds = [null, 'Text', 'Method', 'Function', 'Constructor', 'Field',
  'Variable', 'Class', 'Interface', 'Module', 'Property', 'Unit', 'Value',
  'Enum', 'Keyword', 'Snippet', 'Color', 'File', 'Reference', 'Folder',
  'EnumMember', 'Constant', 'Struct', 'Event', 'Operator', 'TypeParameter'];

function completion(value) {
  const item = new vscode.CompletionItem(value.label, vscode.CompletionItemKind[kinds[value.kind]]);
  item.detail = value.detail;
  item.documentation = text(value.documentation);
  item.sortText = value.sortText;
  item.filterText = value.filterText;
  if (value.textEdit) {
    item.range = range(value.textEdit.range);
    item.insertText = value.textEdit.newText;
  } else {
    item.insertText = value.insertText || value.label;
  }
  return item;
}

function signatures(reply) {
  const result = new vscode.SignatureHelp();
  result.activeSignature = reply.activeSignature ?? 0;
  result.activeParameter = reply.activeParameter ?? 0;
  result.signatures = reply.signatures.map(s => {
    const item = new vscode.SignatureInformation(s.label, text(s.documentation));
    item.parameters = (s.parameters || []).map(p => new vscode.ParameterInformation(p.label, text(p.documentation)));
    item.activeParameter = s.activeParameter;
    return item;
  });
  return result;
}

function symbol(s) {
  const item = new vscode.DocumentSymbol(s.name, s.detail || '', s.kind - 1, range(s.range), range(s.selectionRange));
  item.children = (s.children || []).map(symbol);
  return item;
}

function workspaceEdit(doc, reply) {
  const changes = Object.entries(reply.changes || {});
  if (changes.length !== 1 || changes[0][0] !== doc.uri.toString() || reply.documentChanges) {
    throw new Error('KScript can only edit the current file.');
  }
  const edit = new vscode.WorkspaceEdit();
  for (const change of changes[0][1]) edit.replace(doc.uri, range(change.range), change.newText);
  return edit;
}

function registerProviders(selector, capabilities, server, documents, registrations, docs) {
  async function request(method, doc, token, at, extra = {}) {
    const uri = doc.uri.toString();
    const version = doc.version;
    const current = () => workspace.isTrusted && !token.isCancellationRequested &&
      !doc.isClosed && doc.version === version && documents.get(uri) === doc;
    if (!current()) return;
    const params = { textDocument: { uri }, ...extra };
    if (at) params.position = point(at);
    try {
      const result = await server.request('textDocument/' + method, params);
      if (current() && result != null) return result;
    } catch (error) {
      if (current()) throw error;
    }
  }

  async function locations(method, doc, at, token, extra) {
    const result = await request(method, doc, token, at, extra);
    if (result) return list(result).filter(l => l.uri === doc.uri.toString()).map(l =>
      new vscode.Location(doc.uri, range(l.range)));
  }

  const c = capabilities;
  if (c.completionProvider) registrations.push(languages.registerCompletionItemProvider(selector, {
    resolveCompletionItem: item => docs.suggest(item),
    async provideCompletionItems(doc, at, token) {
      const reply = await request('completion', doc, token, at);
      if (reply) {
        const items = [...statements(doc, at), ...reply.items.map(completion)];
        docs.remember(items);
        return new vscode.CompletionList(items, reply.isIncomplete);
      }
    },
  }, ...(c.completionProvider.triggerCharacters || [])));

  if (c.hoverProvider) registrations.push(languages.registerHoverProvider(selector, {
    async provideHover(doc, at, token) {
      const page = await docs.provideHover(doc, at);
      if (page && !token.isCancellationRequested) return page;
      const reply = await request('hover', doc, token, at);
      if (reply) return new vscode.Hover(new vscode.MarkdownString().appendText(text(reply.contents)),
        reply.range && range(reply.range));
    },
  }));

  if (c.definitionProvider) registrations.push(languages.registerDefinitionProvider(selector, {
    async provideDefinition(doc, at, token) {
      const matches = await locations('definition', doc, at, token);
      return matches?.length || token.isCancellationRequested ? matches : docs.provideDefinition(doc, at, token);
    },
  }));
  if (c.typeDefinitionProvider) registrations.push(languages.registerTypeDefinitionProvider(selector, {
    provideTypeDefinition: (doc, at, token) => locations('typeDefinition', doc, at, token),
  }));
  if (c.referencesProvider) registrations.push(languages.registerReferenceProvider(selector, {
    provideReferences: (doc, at, context, token) =>
      locations('references', doc, at, token, { context: { includeDeclaration: context.includeDeclaration } }),
  }));
  if (c.signatureHelpProvider) registrations.push(languages.registerSignatureHelpProvider(selector, {
    async provideSignatureHelp(doc, at, token) {
      const reply = await request('signatureHelp', doc, token, at);
      if (reply) return signatures(reply);
    },
  }, ...(c.signatureHelpProvider.triggerCharacters || [])));

  if (c.documentSymbolProvider) registrations.push(languages.registerDocumentSymbolProvider(selector, {
    async provideDocumentSymbols(doc, token) {
      const reply = await request('documentSymbol', doc, token);
      return reply?.map(symbol);
    },
  }));

  if (c.documentHighlightProvider) registrations.push(languages.registerDocumentHighlightProvider(selector, {
    async provideDocumentHighlights(doc, at, token) {
      const reply = await request('documentHighlight', doc, token, at);
      return reply?.map(h => new vscode.DocumentHighlight(range(h.range), (h.kind || 1) - 1));
    },
  }));

  if (c.foldingRangeProvider) registrations.push(languages.registerFoldingRangeProvider(selector, {
    async provideFoldingRanges(doc, _context, token) {
      const reply = await request('foldingRange', doc, token);
      return reply?.map(f => new vscode.FoldingRange(f.startLine, f.endLine));
    },
  }));

  if (c.inlayHintProvider) registrations.push(languages.registerInlayHintsProvider(selector, {
    async provideInlayHints(doc, span, token) {
      const reply = await request('inlayHint', doc, token, null,
        { range: { start: point(span.start), end: point(span.end) } });
      return reply?.map(h => {
        const hint = new vscode.InlayHint(position(h.position), h.label, h.kind);
        hint.paddingLeft = h.paddingLeft;
        hint.paddingRight = h.paddingRight;
        return hint;
      });
    },
  }));

  if (c.semanticTokensProvider?.full) {
    const { tokenTypes, tokenModifiers } = c.semanticTokensProvider.legend;
    registrations.push(languages.registerDocumentSemanticTokensProvider(selector, {
      async provideDocumentSemanticTokens(doc, token) {
        const reply = await request('semanticTokens/full', doc, token);
        if (reply) return new vscode.SemanticTokens(Uint32Array.from(reply.data));
      },
    }, new vscode.SemanticTokensLegend(tokenTypes, tokenModifiers)));
  }

  if (c.codeActionProvider) registrations.push(languages.registerCodeActionsProvider(selector, {
    async provideCodeActions(doc, span, context, token) {
      const kinds = { quickfix: vscode.CodeActionKind.QuickFix, 'refactor.rewrite': vscode.CodeActionKind.RefactorRewrite };
      const diagnostics = context.diagnostics.filter(d => d.source === 'kscript')
        .map(d => ({ code: d.code, message: d.message, range: d.range }));
      const actions = await request('codeAction', doc, token, null, {
        range: { start: point(span.start), end: point(span.end) }, context: { diagnostics, only: context.only ? [context.only.value] : undefined },
      });
      return actions?.filter(a => a.edit && Object.hasOwn(kinds, a.kind)).map(a => {
        const fix = new vscode.CodeAction(a.title, kinds[a.kind]);
        fix.edit = workspaceEdit(doc, a.edit);
        fix.isPreferred = a.isPreferred;
        return fix;
      });
    },
  }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix, vscode.CodeActionKind.RefactorRewrite] }));

  if (c.documentLinkProvider) registrations.push(languages.registerDocumentLinkProvider(selector, {
    async provideDocumentLinks(doc, token) {
      const links = await request('documentLink', doc, token);
      const root = workspace.getWorkspaceFolder(doc.uri);
      if (!root || !links) return [];
      const valid = [];
      for (const link of links) {
        if (!workspace.isTrusted || token.isCancellationRequested) return [];
        if (!link.target) continue;
        const target = vscode.Uri.parse(link.target, true);
        const relative = path.relative(path.dirname(doc.uri.fsPath), target.fsPath);
        if (target.scheme !== 'file' || target.authority !== doc.uri.authority || target.query || target.fragment ||
            path.isAbsolute(relative) || relative.startsWith('..') || !relative.endsWith('.kscript')) continue;
        // Preserve a link to a future module when its path is still missing.
        if (await sourceIn(root, target.fsPath).catch(error => error.code === 'ENOENT')) {
          valid.push(new vscode.DocumentLink(range(link.range), target));
        }
      }
      return valid;
    },
  }));

  if (c.workspace?.fileOperations?.willRename) registrations.push(workspace.onWillRenameFiles(event => {
    if (!workspace.isTrusted) return;
    const pairs = event.files.filter(({ oldUri, newUri }) =>
      [oldUri, newUri].every(uri => uri.scheme === 'file' && /^[a-zA-Z0-9_-][a-zA-Z0-9._-]*\.kscript$/.test(path.basename(uri.fsPath))) &&
      path.dirname(oldUri.fsPath) === path.dirname(newUri.fsPath));
    if (!pairs.length || pairs.length > 64) return;
    const files = pairs.map(({ oldUri, newUri }) => ({ oldUri: oldUri.toString(), newUri: newUri.toString() }));
    const versions = new Map([...documents.values()].map(doc => [doc, doc.version]));
    event.waitUntil(server.request('workspace/willRenameFiles', { files }).then(reply => {
      if (!workspace.isTrusted || !reply?.changes || reply.documentChanges) return;
      const edits = new vscode.WorkspaceEdit();
      for (const [uri, changes] of Object.entries(reply.changes)) {
        const doc = documents.get(uri);
        if (!doc || doc.isClosed || doc.version !== versions.get(doc)) return;
        for (const change of changes) {
          const span = range(change.range);
          const previous = doc.getText(span);
          // This hook runs during a file operation. Only accept the exact
          // relative path substitution requested by the user in this folder.
          if (!pairs.some(({ oldUri, newUri }) =>
            path.dirname(oldUri.fsPath) === path.dirname(doc.uri.fsPath) &&
            previous === './' + path.basename(oldUri.fsPath) &&
            change.newText === './' + path.basename(newUri.fsPath))) return;
          edits.replace(doc.uri, span, change.newText);
        }
      }
      return edits;
    }));
  }));

  if (c.workspaceSymbolProvider) registrations.push(languages.registerWorkspaceSymbolProvider({
    async provideWorkspaceSymbols(query, token) {
      if (!workspace.isTrusted || token.isCancellationRequested) return;
      const symbols = await server.request('workspace/symbol', { query });
      if (!workspace.isTrusted || token.isCancellationRequested) return;
      return symbols?.flatMap(s => {
        const doc = documents.get(s.location.uri);
        if (!doc) return [];
        const location = new vscode.Location(doc.uri, range(s.location.range));
        return [new vscode.SymbolInformation(s.name, s.kind - 1, s.containerName || '', location)];
      });
    },
  }));

  if (c.codeLensProvider) registrations.push(languages.registerCodeLensProvider(selector, {
    async provideCodeLenses(doc, token) {
      if (!workspace.getConfiguration('kscript', doc.uri).get('codeLens.enabled')) return [];
      const lenses = await request('codeLens', doc, token);
      return lenses?.flatMap(({ range: span, command }) => {
        if (command?.command !== 'kscript.showReferences') return [];
        const [uri, at, refs] = command.arguments;
        if (uri !== doc.uri.toString()) return [];
        const locations = refs.filter(r => r.uri === uri).map(r => new vscode.Location(doc.uri, range(r.range)));
        return [new vscode.CodeLens(range(span), {
          title: command.title, command: 'editor.action.showReferences', arguments: [doc.uri, position(at), locations],
        })];
      });
    },
  }));

  if (c.renameProvider) registrations.push(languages.registerRenameProvider(selector, {
    prepareRename: c.renameProvider.prepareProvider ? async (doc, at, token) => {
      const reply = await request('prepareRename', doc, token, at);
      if (reply) return reply.range ? { range: range(reply.range), placeholder: reply.placeholder } : range(reply);
    } : undefined,
    async provideRenameEdits(doc, at, name, token) {
      const reply = await request('rename', doc, token, at, { newName: name });
      if (!reply) return;
      return workspaceEdit(doc, reply);
    },
  }));
}

module.exports = { range, registerProviders };
