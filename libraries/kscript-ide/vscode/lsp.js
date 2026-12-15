// A stdio client for the editor operations supported by kscript/lsp.
// The protocol never asks VS Code to open files, run commands or apply edits.
'use strict';

const { spawn } = require('node:child_process');

const MAX_BYTES = 1024 * 1024;

function client(executable, publish, onFailure) {
  const child = spawn(executable, ['lsp', '--env', 'dev'], {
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
        receive(JSON.parse(body));
      }
    } catch (error) {
      fail(error);
    }
  });

  function send(method, params, id) {
    if (closed) return false;
    const body = JSON.stringify({ jsonrpc: '2.0', method, params, id });
    const bytes = Buffer.byteLength(body);
    if (bytes > MAX_BYTES) return false;
    child.stdin.write('Content-Length: ' + bytes + '\r\n\r\n' + body);
    return true;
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
    async start() {
      const info = await request('initialize', {
        processId: process.pid, rootUri: null,
        initializationOptions: { codeLens: true },
        capabilities: {
          workspace: { fileOperations: { willRename: true } },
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

module.exports = { client };
