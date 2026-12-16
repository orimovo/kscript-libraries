// Offline documentation adapted from the original KScript Docs pane.
// Render only text from the workspace and server, never executable Markdown.
'use strict';
const vscode = require('vscode');
const { commands, window, workspace } = vscode;
const { snippets, example } = require('./helpers');

function escapeHtml(text) {
  return String(text ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

const topic = {
  int: ['Integer', 'A whole number. Use a type annotation to check assignments and parameters.', 'let'],
  bool: ['Boolean', 'A true or false value. Use a condition to choose a branch.', 'if'],
  string: ['String', 'Text in double quotes supports interpolation. Single quotes keep braces literal.', 'echo'],
  money: ['Money', 'A currency and an exact amount in minor units. Multiply by an integer to keep the currency.', 'money'],
  email: ['Email address', 'The native email type checks the address and normalises its domain.', 'email'],
  list: ['List', 'Visit the values in order with a for loop.', 'for'],
  main: ['Program entry point', 'The application starts here on a CLI with automatic main support. Imported modules do not start another program.', 'main'],
  fn: ['Function', 'Declare the parameter types and the type of the returned value.', 'fn'],
  import: ['Module import', 'Use KScript: Add Import to select a local source file or a declared package.', 'import'],
};

function page(signature, description) {
  const name = signature.match(/:\s*(\w+)\??$/)?.[1] || signature.match(/^(?:fn )?(\w+)/)?.[1];
  const [title, summary, prefix] = topic[name] || [];
  const snippet = snippets.find(s => s.prefix === prefix || s.prefix === name);
  const heading = title || snippet?.description || (signature === 'KScript Docs' ? 'Start here' : 'Symbol');
  const sample = snippet ? example(snippet.prefix) : undefined;
  const explanation = [description, summary].filter(Boolean).map(s => '<p>' + escapeHtml(s) + '</p>').join('');
  return `<!doctype html>
<html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
body {padding:12px 14px;line-height:1.5;color:var(--vscode-foreground)}
header {font-size:11px;color:var(--vscode-descriptionForeground);letter-spacing:.06em;text-transform:uppercase}
h2 {font-size:1.2em;font-weight:600} h3 {font-size:1em;margin:20px 0 6px}
code,pre {font-family:var(--vscode-editor-font-family);font-size:var(--vscode-editor-font-size)}
pre {padding:10px;background:var(--vscode-textCodeBlock-background);border-radius:5px}
pre,p {white-space:pre-wrap;overflow-wrap:anywhere} summary {cursor:pointer;padding:4px 0}
section {border-top:1px solid var(--vscode-panel-border);margin-top:18px}
code {color:var(--vscode-textPreformat-foreground)}
</style></head><body><header>KScript · Reference</header>
<h2>${escapeHtml(heading)}</h2>${signature === 'KScript Docs' ? '' : '<pre>' + escapeHtml(signature) + '</pre>'}
${explanation}
${sample ? '<h3>Example</h3><pre>' + escapeHtml(sample) + '</pre>' : ''}
<section><h3>Quick reference</h3>
${snippets.map(s => '<details><summary><code>' + escapeHtml(s.prefix) + '</code> · ' + escapeHtml(s.description) + '</summary><pre>' +
    escapeHtml(example(s.prefix)) + '</pre></details>').join('')}
</section><p>Search Docs finds symbols and examples. Pin retains this page as you edit.</p></body></html>`;
}

function registerDocs(context, executable) {
  let view, connection, timer;
  let revision = 0;
  let pinned = false;

  function render(signature, description) {
    if (view) view.webview.html = page(signature, description);
  }
  function follow() {
    clearTimeout(timer);
    const id = ++revision;
    if (!view?.visible || pinned || !workspace.isTrusted) return;
    const editor = window.activeTextEditor;
    const doc = editor?.document;
    if (!connection) return render('KScript Docs', 'Start a developer language server with documentation support.');
    if (!doc || !connection.documents.has(doc.uri.toString())) {
      return render('KScript Docs', 'Open a KScript file or use Search Docs.');
    }
    const version = doc.version;
    timer = setTimeout(async () => {
      try {
        const reply = await connection.server.request('textDocument/hover', {
          textDocument: { uri: doc.uri.toString() }, position: editor.selection.active,
        });
        if (id !== revision || doc.version !== version || doc.isClosed) return;
        if (!reply) return render('KScript Docs', 'Move the caret to a name or use Search Docs.');
        const [signature, ...description] = reply.contents.value.split('\n\n');
        render(signature, description.join('\n\n'));
      } catch (error) {
        if (id === revision) render('KScript Docs', error.message);
      }
    }, 100);
  }

  function pin(value) {
    pinned = value;
    if (view) view.description = pinned ? 'Pinned' : undefined;
    if (!pinned) follow();
    else ++revision;
  }

  async function search() {
    if (!workspace.isTrusted) return;
    const current = connection;

    const picker = window.createQuickPick();
    picker.placeholder = 'Search KScript types, properties and methods';
    let request = 0;
    async function query(value) {
      const id = ++request;
      picker.busy = true;
      const local = snippets.filter(s => (s.prefix + ' ' + s.description).toLowerCase().includes(value.toLowerCase()))
        .map(s => ({ label: s.prefix, description: s.description, detail: example(s.prefix), snippet: true }));
      picker.items = local;
      try {
        if (!current) return;
        const docs = await current.server.request('kscript/searchDocs', { query: value, limit: 80 });
        if (id === request && Array.isArray(docs)) picker.items = local.concat(docs.map(doc => ({
          label: doc.name, description: doc.signature, detail: doc.description,
        })));
      } catch {
        // The bundled reference remains available if the server is restarting.
      } finally {
        if (id === request) picker.busy = false;
      }
    }
    picker.onDidChangeValue(query);
    picker.onDidAccept(async () => {
      const [selected] = picker.selectedItems;
      if (!selected) return;
      picker.hide();
      await commands.executeCommand('kscript.docsPane.focus');
      pin(true);
      if (selected.snippet) render(selected.label, selected.description);
      else render(selected.description, selected.detail);
    });
    picker.onDidHide(() => { ++request; picker.dispose(); });
    picker.show();
    await query('');
  }

  context.subscriptions.push(
    window.registerWebviewViewProvider('kscript.docsPane', {
      resolveWebviewView(panel) {
        view = panel;
        render('KScript Docs', 'Move the caret to a symbol or expand an example below.');
        panel.webview.options = { enableScripts: false, localResourceRoots: [] };
        panel.onDidDispose(() => { view = undefined; pinned = false; ++revision; });
        panel.onDidChangeVisibility(follow);
        follow();
      },
    }),
    commands.registerCommand('kscript.openDocs', () => commands.executeCommand('kscript.docsPane.focus')),
    commands.registerCommand('kscript.searchDocs', search),
    commands.registerCommand('kscript.pinDocs', () => pin(!pinned)),
    window.onDidChangeActiveTextEditor(follow),
    window.onDidChangeTextEditorSelection(follow),
    { dispose() { clearTimeout(timer); ++revision; } });

  // VS Code starts this read-only MCP service on demand. The CLI still
  // checks the selected tools in each project before serving requests.
  if (vscode.lm?.registerMcpServerDefinitionProvider && vscode.McpStdioServerDefinition) {
    const changed = new vscode.EventEmitter();
    context.subscriptions.push(changed,
      workspace.onDidChangeWorkspaceFolders(() => changed.fire()),
      workspace.onDidChangeConfiguration(e => { if (e.affectsConfiguration('kscript.server.path')) changed.fire(); }),
      vscode.lm.registerMcpServerDefinitionProvider('kscript.docs', {
        onDidChangeMcpServerDefinitions: changed.event,
        provideMcpServerDefinitions() {
          if (!workspace.isTrusted) return [];
          const folders = workspace.workspaceFolders || [];
          return folders.filter(f => f.uri.scheme === 'file').map(folder => {
            const label = folders.length === 1 ? 'KScript Docs' : 'KScript Docs (' + folder.uri.fsPath + ')';
            const definition = new vscode.McpStdioServerDefinition(label, executable(), ['mcp', '--env', 'local']);
            definition.cwd = folder.uri;
            return definition;
          });
        },
      }));
  }

  return {
    connect(server, documents) {
      connection = server ? { server, documents } : undefined;
      follow();
    },
    suggest(item) {
      if (view?.visible && !pinned && item.detail) {
        ++revision;
        render(item.detail, item.documentation);
      }
      return item;
    },
  };
}

module.exports = { registerDocs };
