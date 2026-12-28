// The active buffer and the files of the granted folders can be navigated.
// Only a requested rename can return edits outside the current document.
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

// Keep library literals plain, even if they contain VS Code placeholders.
// Only the client supplies tab stops, after checking the entire edit.
function callText(text, span, doc) {
  if (!vscode.SnippetString || !/^(?:fn )?[\p{L}_][\p{L}\p{N}_]*\([\p{L}\p{N}_:., ?\[\]]*\)$/u.test(text)) return text;
  const prefix = doc.getText(new vscode.Range(new vscode.Position(span.start.line, 0), span.start));
  if (text.startsWith('fn ') || /\bfn\s+$/.test(prefix)) {
    const suffix = doc.lineAt(span.end.line).text.slice(span.end.character);
    if (/^\s*(?:=>|\{|:)/.test(suffix)) return text;
    return new vscode.SnippetString(text + ' {\n\t$0\n}');
  }
  if (!text.endsWith('()')) return text;
  return new vscode.SnippetString(text.slice(0, -1) + '$0)');
}

function completion(value, doc) {
  const item = new vscode.CompletionItem(value.label, vscode.CompletionItemKind[kinds[value.kind]]);
  item.detail = value.detail;
  item.documentation = text(value.documentation);
  item.sortText = value.sortText;
  item.filterText = value.filterText;
  if (value.textEdit) {
    item.range = range(value.textEdit.range);
    item.insertText = callText(value.textEdit.newText, item.range, doc);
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

// "Move to its own file": a new .kscript file beside this one, its text, and
// the change to this one. Nothing else is taken.
function moveEdit(doc, reply) {
  const origin = doc.uri.toString();
  const folder = uri => uri.slice(0, uri.lastIndexOf('/'));
  const [create, ...changes] = reply.documentChanges || [];
  const target = create?.uri;
  if (create?.kind !== 'create' || typeof target !== 'string' || !target.endsWith('.kscript')
      || folder(target) !== folder(origin) || changes.some(c => ![origin, target].includes(c.textDocument?.uri))) {
    throw new Error('KScript can only make a file beside this one.');
  }
  const edit = new vscode.WorkspaceEdit();
  const made = vscode.Uri.parse(target);
  edit.createFile(made, { overwrite: false, ignoreIfExists: false });
  for (const change of changes) {
    for (const part of change.edits) {
      edit.replace(change.textDocument.uri === origin ? doc.uri : made, range(part.range), part.newText);
    }
  }
  return edit;
}

function registerProviders(selector, capabilities, server, documents, registrations, docs, project) {
  async function request(method, doc, token, at, extra = {}) {
    const uri = doc.uri.toString();
    const version = doc.version;
    const current = () => workspace.isTrusted && (!project || project.current()) && !token.isCancellationRequested &&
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
    const version = doc.version;
    const result = await request(method, doc, token, at, extra);
    if (!result) return;
    const matches = [];
    const origin = doc.uri.toString();
    const targets = new Map([[origin, doc.uri]]);
    for (const item of list(result)) {
      if (token.isCancellationRequested || !workspace.isTrusted) return;
      if (!targets.has(item.uri) && project) {
        await project.fresh();
        if (project.has(origin)) targets.set(item.uri, await project.target(item.uri));
      }
      const uri = targets.get(item.uri);
      if (uri) matches.push(new vscode.Location(uri, range(item.range)));
    }
    if (!token.isCancellationRequested && workspace.isTrusted && (!project || project.current()) &&
        !doc.isClosed && version === doc.version && documents.get(origin) === doc) return matches;
  }

  const c = capabilities;
  if (c.completionProvider) registrations.push(languages.registerCompletionItemProvider(selector, {
    resolveCompletionItem: item => docs.suggest(item),
    async provideCompletionItems(doc, at, token) {
      const reply = await request('completion', doc, token, at);
      if (reply) {
        const items = [...statements(doc, at), ...reply.items.map(value => completion(value, doc))];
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
      const kinds = { quickfix: vscode.CodeActionKind.QuickFix, 'refactor.rewrite': vscode.CodeActionKind.RefactorRewrite,
        'refactor.move': vscode.CodeActionKind.RefactorMove };
      const diagnostics = context.diagnostics.filter(d => d.source === 'kscript')
        .map(d => ({ code: d.code, message: d.message, range: d.range }));
      const actions = await request('codeAction', doc, token, null, {
        range: { start: point(span.start), end: point(span.end) }, context: { diagnostics, only: context.only ? [context.only.value] : undefined },
      });
      return actions?.filter(a => a.edit && Object.hasOwn(kinds, a.kind)).map(a => {
        const fix = new vscode.CodeAction(a.title, kinds[a.kind]);
        fix.edit = a.kind === 'refactor.move' ? moveEdit(doc, a.edit) : workspaceEdit(doc, a.edit);
        fix.isPreferred = a.isPreferred;
        return fix;
      });
    },
  }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix, vscode.CodeActionKind.RefactorRewrite, vscode.CodeActionKind.RefactorMove] }));

  if (c.documentLinkProvider) registrations.push(languages.registerDocumentLinkProvider(selector, {
    async provideDocumentLinks(doc, token) {
      const links = await request('documentLink', doc, token);
      const root = workspace.getWorkspaceFolder(doc.uri);
      if (!root || !links) return [];
      if (links.length) await project?.fresh();
      const valid = [];
      for (const link of links) {
        if (!workspace.isTrusted || token.isCancellationRequested) return [];
        if (!link.target) continue;
        if (project?.has(doc.uri.toString())) {
          const target = await project.target(link.target);
          if (target) valid.push(new vscode.DocumentLink(range(link.range), target));
          continue;
        }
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

  // A WorkspaceEdit is atomic. Reject the whole preview on a stale version,
  // unknown document, changed snapshot, bad range or unexpected replacement.
  function preview(token) {
    const versions = new Map([...documents.values()].map(d => [d, d.version]));
    const stale = () => !workspace.isTrusted || (project && !project.current()) || token?.isCancellationRequested ||
      versions.size !== documents.size || [...documents.values()].some(d => d.isClosed || versions.get(d) !== d.version);
    return async (reply, valid) => {
      if (stale() || !reply?.changes || reply.documentChanges) return;
      await project?.fresh();
      const edits = new vscode.WorkspaceEdit();
      let count = 0;
      for (const [key, changes] of Object.entries(reply.changes)) {
        const doc = documents.get(key);
        const file = project && await project.checked(key, !doc);
        if (stale() || (project && !file) || (!doc && workspace.textDocuments.some(d => d.uri.toString() === key))) return;
        const uri = doc?.uri || file?.uri;
        if (!uri) return;
        const lines = (doc ? doc.getText() : file.text).split(/\r\n?|\n/);
        for (const change of changes) {
          const span = range(change.range);
          const { start, end } = span;
          if (++count > 1024 || start.line !== end.line || start.character < 0 || start.character >= end.character ||
              !lines[start.line] || end.character > lines[start.line].length) return;
          const previous = lines[start.line].slice(start.character, end.character);
          if (!valid(uri, previous, change.newText)) return;
          edits.replace(uri, span, change.newText);
        }
      }
      if (!stale()) return edits;
    };
  }

  if (c.workspace?.fileOperations?.willRename) registrations.push(workspace.onWillRenameFiles(event => {
    if (!workspace.isTrusted || (project && !project.current())) return;
    const pairs = event.files.filter(({ oldUri, newUri }) =>
      [oldUri, newUri].every(uri => uri.scheme === 'file' && !uri.authority && !uri.query && !uri.fragment &&
        /^[a-zA-Z0-9_-][a-zA-Z0-9._-]*\.kscript$/.test(path.basename(uri.fsPath))) &&
      path.dirname(oldUri.fsPath) === path.dirname(newUri.fsPath));
    if (!pairs.length || pairs.length > 64) return;
    const files = pairs.map(({ oldUri, newUri }) => ({ oldUri: oldUri.toString(), newUri: newUri.toString() }));
    const edits = preview();
    const request = async () => {
      await project?.fresh();
      // A file that no program uses has no import to change.
      const known = project ? files.filter(({ oldUri }) => project.has(oldUri)) : files;
      return known.length ? server.request('workspace/willRenameFiles', { files: known }) : undefined;
    };
    event.waitUntil(request().then(reply =>
      edits(reply, (source, oldPath, newPath) => pairs.some(({ oldUri, newUri }) => {
        const dir = path.dirname(source.fsPath);
        return (project || path.dirname(oldUri.fsPath) === dir) &&
          (oldPath.startsWith('./') || oldPath.startsWith('../')) &&
          path.resolve(dir, oldPath) === oldUri.fsPath &&
          newPath === oldPath.slice(0, oldPath.lastIndexOf('/') + 1) + path.basename(newUri.fsPath);
      }))));
  }));

  if (c.workspaceSymbolProvider) registrations.push(languages.registerWorkspaceSymbolProvider({
    async provideWorkspaceSymbols(query, token) {
      if (!workspace.isTrusted || token.isCancellationRequested) return;
      const symbols = await server.request('workspace/symbol', { query });
      if (!workspace.isTrusted || token.isCancellationRequested) return;
      const matches = [];
      const targets = new Map();
      if (symbols?.length) await project?.fresh();
      for (const s of symbols || []) {
        if (!workspace.isTrusted || token.isCancellationRequested) return;
        const key = s.location.uri;
        if (!targets.has(key)) {
          targets.set(key, project ? await project.target(key) : documents.get(key)?.uri);
        }
        const uri = targets.get(key);
        if (!uri) continue;
        const location = new vscode.Location(uri, range(s.location.range));
        matches.push(new vscode.SymbolInformation(s.name, s.kind - 1, s.containerName || '', location));
      }
      if (workspace.isTrusted && !token.isCancellationRequested && (!project || project.current())) return matches;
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
      const origin = doc.uri.toString();
      const edits = preview(token);
      const reply = await request('rename', doc, token, at, { newName: name });
      if (!reply) return;
      await project?.fresh();
      if (!project?.has(origin)) return workspaceEdit(doc, reply);
      if (!Object.hasOwn(reply.changes || {}, origin)) return;
      if (!/^[\p{L}\p{N}_]+$/u.test(name)) return;
      let original;
      return edits(reply, (_, previous, next) => {
        original ??= previous;
        return next === name && previous === original && /^[\p{L}\p{N}_]+$/u.test(previous);
      });
    },
  }));
}

module.exports = { range, registerProviders };
