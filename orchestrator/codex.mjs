import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { hostEnv, runProcess } from './process.mjs';

export async function codexTask(root, role, input, properties, { maxStringLength = 2000 } = {}) {
  const instructions = await readFile(join(root, 'agents', role + '.md'), 'utf8');
  const scratch = await mkdtemp(join(tmpdir(), 'shortener-codex-'));
  try {
    const schema = {
      type: 'object', properties, additionalProperties: false, required: Object.keys(properties),
    };
    const schemaFile = join(scratch, 'response.schema.json');
    await writeFile(schemaFile, JSON.stringify(schema), { mode: 0o600 });
    const args = [
      '--ask-for-approval', 'never', 'exec', '--ephemeral',
      '--ignore-user-config', '--skip-git-repo-check', '--sandbox', 'read-only',
      '--disable', 'shell_tool', '--disable', 'unified_exec',
      '--disable', 'plugins', '--disable', 'remote_plugin',
      '--disable', 'standalone_web_search', '--disable', 'skill_search',
      '--json', '--output-schema', schemaFile, '--cd', scratch, '-',
    ];
    const result = await runProcess('codex', args, {
      cwd: scratch, env: hostEnv(), timeout: 120_000,
      input: instructions + '\n\nInput:\n' + JSON.stringify(input),
    });
    if (result.exit !== 0) {
      throw Object.assign(new Error('Codex task failed'), { code: 'CODEX_EXIT', detail: { exit: result.exit, role } });
    }
    const events = result.stdout.trim().split('\n').map(line => JSON.parse(line));
    const items = events.filter(event => event.type === 'item.completed').map(event => event.item);
    if (items.some(item => !['reasoning', 'agent_message'].includes(item.type))) {
      throw Object.assign(new Error('Unexpected agent tool use'), { code: 'CODEX_TOOL_EVENT' });
    }
    const thread = events.find(event => event.type === 'thread.started')?.thread_id;
    const completion = events.find(event => event.type === 'turn.completed');
    const raw = items.findLast(item => item.type === 'agent_message')?.text;
    if (!thread || !completion || !raw) {
      throw Object.assign(new Error('Incomplete Codex event stream'), { code: 'CODEX_INCOMPLETE' });
    }
    const value = JSON.parse(raw);
    const invalidFields = Object.entries(properties).filter(([key, contract]) => !matches(value?.[key], contract, maxStringLength))
      .map(([key]) => key);
    if (!value || Array.isArray(value) || Object.keys(value).length !== Object.keys(properties).length || invalidFields.length) {
      throw Object.assign(new Error('Invalid role output'), { code: 'CODEX_CONTRACT', detail: { role, thread, invalidFields } });
    }
    return { value, detail: { role, adapter: 'codex-cli', thread, exit: result.exit, usage: completion.usage } };
  } finally {
    await rm(scratch, { recursive: true, force: true });
  }
}

function matches(value, contract, maxStringLength) {
  if (contract.enum && !contract.enum.includes(value)) return false;
  if (contract.type === 'integer') return Number.isSafeInteger(value);
  if (contract.type === 'string') return typeof value === 'string' && value.length > 0 && value.length < maxStringLength;
  if (contract.type === 'array') {
    return Array.isArray(value) && value.length > 0 && value.length < 12
      && value.every(item => matches(item, contract.items, maxStringLength));
  }
  return false;
}
