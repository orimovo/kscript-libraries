// Starts the debugger. A launch configuration is a file of the project, so
// the rights it lists are only what it asks for. A person gives them.
'use strict';
const vscode = require('vscode');
const fs = require('node:fs/promises');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const { commands, debug, window, workspace } = vscode;

const REMEMBERED = 'kscript.debugRights';
const MOST = { grants: 64, text: 4096, remembered: 200 };
const ONCE = 'Allow Once';
const ALWAYS = 'Always for This Folder';

// The rights a program can have while debugging, in words. A strong one can
// run other programs or change files, so it is asked for each time.
const RIGHTS = {
  '--read': { folder: 'Read files below' },
  '--write': { folder: 'Add files below' },
  '--edit': { folder: 'Change and delete files below', strong: true },
  '--public': { folder: 'Send files to browsers from' },
  '--service': { file: 'Start and use the program', strong: true },
  '--exec': { file: 'Run the program', strong: true },
  '--read-env': { name: 'Read the environment variable' },
  '--connect': { name: 'Connect to' },
  '--listen': { name: 'Answer web requests on' },
  '--port': { name: 'Answer web requests on this computer, port' },
  '--serve': { alone: 'Answer web requests on this computer' },
};

// Text that could look like another line or order of the question.
const PLAIN = /^[^\p{Cc}\p{Cf}\p{Zl}\p{Zp}]*$/u;

function inside(folder, file) {
  const relative = path.relative(folder, file);
  return !path.isAbsolute(relative) && relative.split(path.sep)[0] !== '..';
}

async function real(file, what) {
  try {
    return await fs.realpath(file);
  } catch {
    throw new Error(`${what} does not exist: ${file}`);
  }
}

async function exists(file) {
  return fs.access(file).then(() => true, () => false);
}

// The folder of the nearest kscript.json, else of the script.
async function projectOf(program, root) {
  const own = path.dirname(program);
  if (!root || !inside(root, own)) return own;
  for (let folder = own; inside(root, folder); folder = path.dirname(folder)) {
    if (await exists(path.join(folder, 'kscript.json'))) return folder;
    if (folder === path.dirname(folder)) break;
  }
  return own;
}

// Every right with the folder, address or program it really means.
async function rights({ grants, env }, folder, root) {
  if (grants === undefined) return { flags: [], lines: [], strong: false };
  const valid = Array.isArray(grants) && grants.length <= MOST.grants
    && grants.every(word => typeof word === 'string' && word && word.length <= MOST.text && PLAIN.test(word));
  if (!valid) throw new Error('grants is a list of words of the command line, such as ["--read", "data"].');
  const flags = [];
  const lines = [];
  let strong = false;
  for (let i = 0; i < grants.length; i++) {
    const flag = grants[i];
    const right = Object.hasOwn(RIGHTS, flag) && RIGHTS[flag];
    if (!right) throw new Error(`The debugger cannot give ${flag}. It gives ${Object.keys(RIGHTS).join(', ')}.`);
    strong ||= !!right.strong;
    flags.push(flag);
    if (right.alone) {
      lines.push(right.alone);
      continue;
    }
    const given = grants[++i];
    if (given === undefined || given.startsWith('--')) throw new Error(`${flag} needs a value after it in grants.`);
    if (right.name) {
      flags.push(given);
      const set = flag === '--read-env' && env && Object.hasOwn(env, given);
      lines.push(`${right.name} ${given}` + (set ? ', which the launch configuration sets' : ''));
      continue;
    }
    const target = await real(path.resolve(folder, given), `The path of ${flag}`);
    if (!PLAIN.test(target)) throw new Error(`The path of ${flag} has a character that cannot be shown.`);
    flags.push(target);
    const beyond = right.folder && !inside(root || folder, target);
    lines.push(`${right.folder || right.file} ${target}` + (beyond ? '\n    Warning: this is outside the project' : ''));
  }
  return { flags, lines, strong };
}

function registerDebugger(context, { executable, activeFile }) {
  // What a person agreed to, until its session starts. The configuration
  // only names it, and a name that a project makes up is not here.
  const agreed = new Map();
  const initial = context.extension.packageJSON.contributes.debuggers[0].initialConfigurations[0];

  async function agree(program, folder, { flags, lines, strong }) {
    if (!flags.length) return true;
    const key = JSON.stringify([folder, program, flags]);
    const known = context.globalState.get(REMEMBERED, []);
    if (!strong && known.includes(key)) return true;
    const choice = await window.showWarningMessage(`Debug ${path.basename(program)} with these rights?`,
      { modal: true, detail: `${program}\n\n${lines.join('\n')}` }, ONCE, ...(strong ? [] : [ALWAYS]));
    if (choice === ALWAYS && !strong) {
      await context.globalState.update(REMEMBERED, [...known.filter(k => k !== key), key].slice(-MOST.remembered));
      return true;
    }
    return choice === ONCE;
  }

  async function prepare(folder, config) {
    const doc = await activeFile();
    if (typeof config.program !== 'string' || !path.isAbsolute(config.program)
        || !config.program.endsWith('.kscript') || !PLAIN.test(config.program)) {
      throw new Error('Open the .kscript file to debug, or name one of the project as the program.');
    }
    const root = folder && await real(folder.uri.fsPath, 'The workspace folder');
    const program = await real(config.program, 'The program');
    const active = doc && path.relative(doc.uri.fsPath, config.program) === '';
    if (!active && !(root && inside(root, program))) {
      throw new Error('Open the .kscript file to debug, or name one of the project as the program.');
    }
    const environment = config.environment ?? 'dev';
    if (!['dev', 'local'].includes(environment)) {
      throw new Error('The environment of the debugger is dev or local.');
    }
    let cwd = await projectOf(program, root);
    if (config.cwd !== undefined) {
      if (typeof config.cwd !== 'string') throw new Error('cwd is a folder of the project.');
      const base = root || path.dirname(program);
      cwd = await real(path.resolve(base, config.cwd), 'The folder of cwd');
      if (!inside(base, cwd)) throw new Error('cwd is a folder of the project, and not one outside it.');
    }
    const asked = await rights(config, cwd, root);
    if (!await agree(program, root || cwd, asked)) return null;
    if (!workspace.isTrusted) return null;
    const { grants, ...rest } = config;
    const token = randomUUID();
    agreed.set(token, { args: ['debug', '--env', environment, ...asked.flags], cwd });
    return { ...rest, cwd, environment, kscriptSession: token };
  }

  context.subscriptions.push(commands.registerCommand('kscript.debug', async () => {
    const doc = await activeFile();
    if (doc) await debug.startDebugging(workspace.getWorkspaceFolder(doc.uri), { ...initial, program: doc.uri.fsPath });
  }), commands.registerCommand('kscript.forgetDebugRights', async () => {
    await context.globalState.update(REMEMBERED, undefined);
    window.showInformationMessage('KScript asks again before a program is debugged with rights.');
  }), debug.registerDebugConfigurationProvider('kscript', {
    resolveDebugConfiguration(_folder, config) {
      if (!workspace.isTrusted) return null;
      if (!config.request && !config.name) Object.assign(config, initial);
      if (config.request !== 'launch' || config.debugServer !== undefined) {
        window.showErrorMessage('KScript starts the program itself. Use "request": "launch" without a debugServer.');
        return null;
      }
      // It would hand the script a variable that nobody let it read.
      const text = JSON.stringify(config);
      const at = text.indexOf('${env:');
      if (at !== -1) {
        const name = text.slice(at + '${env:'.length).split('}', 1)[0];
        window.showErrorMessage(`A launch configuration cannot use \${env:${name}}. `
          + `Add "grants": ["--read-env", "${name}"], and read it in the script.`);
        return null;
      }
      return config;
    },
    async resolveDebugConfigurationWithSubstitutedVariables(folder, config) {
      if (!workspace.isTrusted) return null;
      try {
        return await prepare(folder, config);
      } catch (error) {
        window.showErrorMessage(error.message);
        return null;
      }
    },
  }), debug.registerDebugAdapterDescriptorFactory('kscript', {
    async createDebugAdapterDescriptor(session) {
      if (!workspace.isTrusted) throw new Error('KScript debugging requires a trusted workspace.');
      const file = executable();
      try {
        await fs.access(file, fs.constants.X_OK);
      } catch {
        throw new Error('Install the KScript developer CLI or set kscript.server.path to its executable.');
      }
      const token = session.configuration.kscriptSession;
      const start = agreed.get(token);
      // Each start asks again, or finds what is remembered.
      agreed.delete(token);
      if (!start) throw new Error('Start debugging again from the Run view.');
      return new vscode.DebugAdapterExecutable(file, start.args, { cwd: start.cwd });
    },
  }));
}

module.exports = { registerDebugger };
