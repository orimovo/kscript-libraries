// Offline documentation. No scripts, local assets or active links in the view.
'use strict';

const vscode = require('vscode');
const { commands, window, workspace } = vscode;

function html(value) {
  return (value || '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

function registerDocs(context, executable) {
  let view, connection, timer;
  let revision = 0;
  let pinned = false;

  function render(signature, description) {
    if (!view) return;
    view.webview.html = `<!doctype html>
<html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
body { padding: 6px 14px; }
pre { background: var(--vscode-textCodeBlock-background); padding: 12px; font-family: var(--vscode-editor-font-family); }
pre, p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.5; }
</style></head>
<body><pre>${html(signature)}</pre><p>${html(description)}</p></body></html>`;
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
    if (!current) return window.showInformationMessage('Start a KScript language server with documentation support.');
    const picker = window.createQuickPick();
    picker.placeholder = 'Search KScript types, properties and methods';
    let request = 0;
    async function query(value) {
      const id = ++request;
      picker.busy = true;
      try {
        const docs = await current.server.request('kscript/searchDocs', { query: value, limit: 80 });
        if (id === request) picker.items = docs.map(doc => ({
          label: doc.name, description: doc.signature, detail: doc.description,
        }));
      } catch (error) {
        if (id === request) window.showErrorMessage(error.message);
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
      render(selected.description, selected.detail);
    });
    picker.onDidHide(() => { ++request; picker.dispose(); });
    picker.show();
    await query('');
  }

  context.subscriptions.push(
    window.registerWebviewViewProvider('kscript.docsPane', {
      resolveWebviewView(panel) {
        view = panel;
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
