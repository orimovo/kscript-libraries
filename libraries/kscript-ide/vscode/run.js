// Runs a docs example through `kscript mcp` and its run_code tool, which gives
// no rights: no files, network, environment or programs, with memory and time
// limits. The server starts in an empty folder of its own, never in the
// workspace, so nothing of a project is read.
'use strict';
const { spawn } = require('node:child_process');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const MAX_CODE = 64 * 1024;
const MAX_REPLY = 1024 * 1024;
// The least project that starts the assistant server.
const MANIFEST = JSON.stringify({ schemaVersion: 1, dependencies: { 'kscript/mcp': { version: '0.1.0' } } });

function call(executable, cwd, code) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, ['mcp', '--env', 'local'], { cwd, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
    let out = '', result, failure;
    const stop = error => { failure ??= error; child.kill(); };
    const timer = setTimeout(() => stop(new Error('The example did not finish in time.')), 30000);
    const send = message => child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      out += chunk;
      if (out.length > MAX_REPLY) return stop(new Error('The example printed too much.'));
      for (let end; (end = out.indexOf('\n')) >= 0; out = out.slice(end + 1)) {
        let message;
        try { message = JSON.parse(out.slice(0, end)); } catch { continue; }
        if (message.id !== 2) continue;
        result = message;
        child.stdin.end();
      }
    });
    child.stdin.on('error', () => {});
    child.on('error', stop);
    child.on('close', () => {
      clearTimeout(timer);
      if (result && !failure) resolve(result);
      else reject(failure || new Error('KScript could not run the example. Update the developer installation.'));
    });
    send({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {},
      clientInfo: { name: 'kscript-ide', version: '1' } } });
    send({ method: 'notifications/initialized' });
    send({ id: 2, method: 'tools/call', params: { name: 'run_code', arguments: { code } } });
  });
}

/** What the pane shows for one reply, as plain text. */
function report(reply) {
  const text = reply.result?.content?.[0]?.text;
  let value;
  try { value = JSON.parse(text); } catch { /* A refusal in words. */ }
  if (typeof value?.output !== 'string') {
    return value?.busy ? 'Another example is running.'
      : value?.message || value?.code || text || reply.error?.message || 'KScript could not run the example.';
  }
  const lines = [value.output.replace(/\n$/, '')];
  if (value.cut) lines.push('(output cut)');
  const d = value.diagnostic;
  if (d) lines.push([d.code, d.message].filter(Boolean).join(': ') + (d.span ? ' (line ' + d.span.line + ')' : ''), d.help);
  else if (value.exitCode !== 0) lines.push('Exit code ' + value.exitCode);
  return lines.filter(Boolean).join('\n') || '(no output)';
}

let running = false;

/** Text to show for a run, or undefined when the workspace is not trusted. */
async function runExample(workspace, executable, code) {
  if (!workspace.isTrusted || typeof code !== 'string') return;
  if (Buffer.byteLength(code) > MAX_CODE) return 'An example can be at most 64 KiB.';
  if (running) return 'Another example is running.';
  running = true;
  let folder;
  try {
    folder = await fs.mkdtemp(path.join(os.tmpdir(), 'kscript-docs-run-'));
    await fs.writeFile(path.join(folder, 'kscript.json'), MANIFEST, { flag: 'wx', mode: 0o600 });
    return report(await call(executable(), folder, code));
  } catch (error) {
    return error.message;
  } finally {
    running = false;
    if (folder) await fs.rm(folder, { recursive: true, force: true }).catch(() => {});
  }
}

module.exports = { runExample };
