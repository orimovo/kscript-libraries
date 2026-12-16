// Native equivalent of the original Run Command picker. The CLI advertises
// built-in names via context. Only offer forms we know how to run safely.
'use strict';

const serve = {
  label: 'serve', detail: 'Serve the project on this computer', args: ['run', '.', '--serve'],
  fields: [
    { option: '--listen', value: '8080', prefix: '127.0.0.1:', max: 65535, detail: 'Loopback port' },
    { option: '--workers', value: '1', max: 32, detail: 'Concurrent request handlers' },
    { option: '--read', arg: 'data', detail: 'Allow the site to read files in ./data (web starter)' },
  ],
};

const forms = [
  { label: 'run', detail: 'Run the project entry', args: ['run', '.'],
    fields: [{ option: '--gc-stats', detail: 'Report memory management statistics' }] },
  serve,
  { label: 'check', detail: 'Check the project entry and its imports in Problems', args: ['check', '.'] },
  { label: 'test', detail: 'Run tests in this project', args: ['test', '.'] },
  { label: 'fmt', detail: 'Format project sources in the editor', args: ['fmt'] },
  { label: 'lib list', detail: 'List project libraries', args: ['lib', 'list'],
    fields: [{ option: '--global', detail: 'List installed tools instead' }] },
  { label: 'make --list', detail: 'List file generators', args: ['make', '--list'] },
  { label: 'context', detail: 'Show the installed CLI and linked tools', args: ['context'] },
  { label: 'describe', detail: 'Show the language catalogue', args: ['describe'] },
];

async function readCatalog(executable, cwd, execFile) {
  const { stdout } = await execFile(executable, ['context', '--env', 'dev', '--json'],
    { cwd, windowsHide: true, timeout: 15000 });
  const { schemaVersion, result } = JSON.parse(stdout);
  if (schemaVersion !== 1 || !Array.isArray(result?.commands)) throw new Error('Invalid KScript command catalogue.');
  return forms.filter(form => result.commands.includes(form.args[0])
    && (form !== serve || result.host === true)
    && (form.label !== 'fmt' || result.toolLibraries?.['kscript/fmt']?.dispatch));
}

// Keep edits separate from the preview. Only the final Run pick returns argv.
async function pickCommand(vscode, commands, folder) {
  const { window, workspace } = vscode;
  const picked = commands ? await window.showQuickPick(commands, {
    title: 'KScript: Run Command', matchOnDetail: true,
  }) : serve;
  const form = (commands || [serve]).find(item => item.label === picked?.label);
  if (!form) return;
  const values = new Map();
  while (workspace.isTrusted) {
    const args = [...form.args];
    const items = [];
    for (const field of form.fields || []) {
      const value = values.get(field) ?? field.value;
      if (value) {
        args.push(field.option);
        if (field.max) args.push((field.prefix || '') + value);
        else if (field.arg) args.push(field.arg);
      }
      items.push({
        label: (value ? '$(check) ' : '') + field.option,
        description: field.max ? value : field.arg, detail: field.detail, field,
      });
    }
    args.push('--env', 'dev');
    const title = form.label === 'fmt' ? 'Format Project' : 'kscript ' + args.join(' ');
    // Some hosts display only the placeholder and items, without the title.
    items.push({ label: '$(play) Run', description: folder.uri.fsPath, detail: title, run: true });
    const choice = await window.showQuickPick(items, { title, placeHolder: form.detail });
    if (!choice || !workspace.isTrusted) return;
    if (choice.run) return { name: form.label, args };
    const field = form.fields?.find(item => item.option === choice.field?.option);
    if (!field) return;
    if (!field.max) {
      values.set(field, !values.get(field));
      continue;
    }
    const validateInput = text => /^[1-9]\d*$/.test(text) && Number(text) <= field.max
      ? undefined : 'Enter a whole number from 1 to ' + field.max + '.';
    const value = await window.showInputBox({
      title: field.option, prompt: field.detail, value: values.get(field) ?? field.value, validateInput,
    });
    if (value !== undefined && !validateInput(value)) values.set(field, value);
  }
}

module.exports = { readCatalog, pickCommand };
