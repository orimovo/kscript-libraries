// A stdio client for the editor operations supported by kscript/lsp.
// The protocol never asks VS Code to open files, run commands or apply edits.
'use strict';

const { spawn } = require('node:child_process');

const MAX_BYTES = 1024 * 1024;

// The folders the server reads are chosen by the extension alone.
function extraArguments(list) {
  const extra = Array.isArray(list) ? list.filter(item => typeof item === 'string') : [];
  if (extra.some(item => /^--workspace(=|$)/.test(item))) {
    throw new Error('kscript.server.extraArgs cannot name folders. Use KScript: Select Project for Navigation.');
  }
  return extra;
}

function client(executable, { publish, watch, onFailure, folders, extra, trace }) {
  const args = folders.flatMap(folder => ['--workspace', folder.uri.fsPath]);
  // VS Code may escape or lowercase a Windows drive. Keep the server's
  // exact URI on the wire so open overlays and disk snapshots coincide.
  const toServer = new Map();
  const toEditor = new Map();
  function decode(key, value) {
    if (key === 'changes' && value && typeof value === 'object') {
      return Object.fromEntries(Object.entries(value).map(([uri, edits]) => [toEditor.get(uri) ?? uri, edits]));
    }
    if (key === 'arguments' && Array.isArray(value) && toEditor.has(value[0])) value[0] = toEditor.get(value[0]);
    return key === 'uri' || key === 'target' ? toEditor.get(value) ?? value : value;
  }
  const child = spawn(executable, ['lsp', ...args, '--env', 'dev', ...extraArguments(extra)], {
    windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
  });
  let buffer = Buffer.alloc(0);
  let nextId = 0;
  let closed = false;
  const pending = new Map();

  function fail(error) {
    if (closed) return;
    closed = true;
    child.kill();
    for (const request of pending.values()) request.reject(error);
    pending.clear();
    onFailure(error);
  }

  function receive(message) {
    if (message.method === 'textDocument/publishDiagnostics') {
      publish(message.params);
      return;
    }
    if (message.method) {
      // The one request the client answers. It names patterns, never folders.
      const known = message.method === 'client/registerCapability' &&
        message.params.registrations.every(item => item.method === 'workspace/didChangeWatchedFiles');
      if (known) watch(message.params.registrations.flatMap(item => item.registerOptions.watchers.map(w => w.globPattern)));
      if (message.id !== undefined) write({ id: message.id, ...(known ? { result: null } : { error: { code: -32601, message: 'Method not found' } }) });
      return;
    }
    const request = pending.get(message.id);
    if (!request) return;
    pending.delete(message.id);
    if (message.error) request.reject(new Error(message.error.message));
    else request.resolve(message.result);
  }

  child.on('error', fail);
  child.stdin.on('error', fail);
  child.on('close', () => fail(new Error('The KScript language server stopped.')));
  child.stdout.on('data', chunk => {
    try {
      buffer = Buffer.concat([buffer, chunk]);
      while (buffer.length) {
        const end = buffer.indexOf('\r\n\r\n');
        if (end < 0 && buffer.length < 8192) return;
        const match = /^Content-Length: (\d+)$/i.exec(buffer.toString('ascii', 0, end));
        if (!match || end > 8192 || Number(match[1]) > MAX_BYTES) {
          throw new Error('Invalid KScript language server response.');
        }
        const size = end + 4 + Number(match[1]);
        if (buffer.length < size) return;
        const body = buffer.toString('utf8', end + 4, size);
        buffer = buffer.subarray(size);
        trace?.('<- ' + body);
        receive(JSON.parse(body, toEditor.size ? decode : undefined));
      }
    } catch (error) {
      fail(error);
    }
  });

  function write(message) {
    const body = JSON.stringify({ jsonrpc: '2.0', ...message });
    const bytes = Buffer.byteLength(body);
    if (closed || bytes > MAX_BYTES) return false;
    trace?.('-> ' + body);
    child.stdin.write('Content-Length: ' + bytes + '\r\n\r\n' + body);
    return true;
  }

  function send(method, params, id) {
    if (closed) return false;
    if (params?.textDocument && toServer.has(params.textDocument.uri)) {
      params = { ...params, textDocument: { ...params.textDocument, uri: toServer.get(params.textDocument.uri) } };
    } else if (method === 'workspace/willRenameFiles' && toServer.size) {
      params = { files: params.files.map(({ oldUri, newUri }) => {
        const old = toServer.get(oldUri) || oldUri;
        // The provider accepts only same-directory moves of simple filenames.
        return { oldUri: old, newUri: old.slice(0, old.lastIndexOf('/')) + newUri.slice(newUri.lastIndexOf('/')) };
      }) };
    } else if (method === 'workspace/didChangeWatchedFiles' && toServer.size) {
      params = { changes: params.changes.map(change => ({ ...change, uri: toServer.get(change.uri) || change.uri })) };
    }
    return write({ method, params, id });
  }

  function request(method, params) {
    const id = ++nextId;
    if (!send(method, params, id)) return Promise.reject(new Error('LSP request unavailable.'));
    const timer = setTimeout(() => fail(new Error('KScript language server timed out.')), 10000);
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
    }).finally(() => clearTimeout(timer));
  }

  return {
    mapUri(server, editor) {
      toServer.set(editor, server);
      toEditor.set(server, editor);
    },
    async start() {
      const info = await request('initialize', {
        processId: process.pid, rootUri: null,
        initializationOptions: { codeLens: true },
        capabilities: {
          workspace: {
            fileOperations: { willRename: true },
            workspaceEdit: { documentChanges: true, resourceOperations: ['create'] },
            didChangeWatchedFiles: { dynamicRegistration: folders.length > 0 },
          },
          textDocument: {
            documentSymbol: { hierarchicalDocumentSymbolSupport: true },
            rename: { prepareSupport: true },
            hover: { contentFormat: ['plaintext'] },
          },
        },
      });
      send('initialized', {});
      return info.capabilities;
    },
    send,
    request,
    async stop() {
      if (closed) return;
      try {
        await request('shutdown', null);
        send('exit', null);
        closed = true;
        child.stdin.end();
      } catch (error) {
        fail(error);
      }
    },
  };
}

module.exports = { client, extraArguments };
