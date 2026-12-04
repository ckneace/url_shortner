import { mkdir, lstat, readFile, realpath } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { brownfieldChecks, brownfieldPlan } from './brownfield.mjs';
import { greenfieldChecks, greenfieldPlan } from './greenfield.mjs';
import { securityChecks, securityPlan } from './security.mjs';
import { digest, Workflow } from './workflow.mjs';

const root = await realpath(fileURLToPath(new URL('../', import.meta.url)));
const statePath = resolve(root, '.orchestrator');
const checkFiles = paths => async () => Promise.all(paths.map(async path => {
  const file = resolve(root, path);
  if (await realpath(file) !== file || !(await lstat(file)).isFile()) {
    throw new Error('Expected a regular workspace file');
  }
  return { path, sha256: digest(await readFile(file)) };
}));
const checks = new Map([
  ['design-files', checkFiles(['AGENTS.md', 'SYSTEM_DESIGN.md', 'ORCHESTRATION.md'])],
  ['service-files', checkFiles(['pom.xml', 'src/main/resources/db/migration/V1__create_url_mappings.sql'])],
  ['setup-file', checkFiles(['README.md'])],
  ...securityChecks(root, statePath),
  ...brownfieldChecks(root, statePath),
  ...greenfieldChecks(root, statePath),
]);

const [command, id, gate, hash, source] = process.argv.slice(2);
const usage = 'Usage: node orchestrator/cli.mjs greenfield-start | greenfield-retry <id> | brownfield-start [prior-run-id] | brownfield-retry <id> | security-start | security-replan <id> <clarification-subject> <human-source>\n'
  + '   or: plan <file> | run <id> | status <id> | approve|reject <id> <gate> <subject> [human-source]';
try {
  if (!['security-start', 'brownfield-start', 'greenfield-start'].includes(command) && (!id
      || !['plan', 'run', 'status', 'approve', 'reject', 'security-replan', 'brownfield-retry', 'greenfield-retry'].includes(command)
      || (['approve', 'reject', 'security-replan'].includes(command) && (!gate || !hash)))) {
    throw new Error(usage);
  }
  await mkdir(statePath, { recursive: true, mode: 0o700 });
  if (await realpath(statePath) !== statePath) throw new Error('Expected a local state directory');
  const stateFile = resolve(statePath, 'state.db');
  const metadata = await lstat(stateFile).catch(error => {
    if (error.code !== 'ENOENT') throw error;
  });
  if (metadata && !metadata.isFile()) throw new Error('Expected a regular state file');
  const workflow = new Workflow(stateFile, checks);
  try {
    let result;
    if (command === 'greenfield-start') result = workflow.create(greenfieldPlan());
    if (command === 'greenfield-retry') {
      if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)) throw new Error('Expected a greenfield run ID');
      const diagnostic = resolve(statePath, id, 'compile-diagnostic.json');
      if (await realpath(diagnostic) !== diagnostic) throw new Error('Expected the scoped compiler diagnostic');
      result = workflow.retryGreenfield(id);
    }
    if (command === 'security-start') result = workflow.create(securityPlan());
    if (command === 'brownfield-start') result = workflow.create(brownfieldPlan(id));
    if (command === 'brownfield-retry') result = workflow.retryRestoredBrownfield(id);
    if (command === 'security-replan') {
      result = workflow.replan(id, securityPlan(true), { gate: 'scope.clarify', subject: gate, source: hash });
    }
    if (command === 'plan') {
      const candidate = JSON.parse(await readFile(id, 'utf8'));
      if (['creation-rate-limit', 'url-expiration', 'basic-url-shortener'].includes(candidate?.scenario)
          || candidate?.tasks?.some(task => typeof task?.check === 'string' && /^(security|brownfield|greenfield)-/.test(task.check))) {
        throw new Error('Use the built-in start command for the gated scenario');
      }
      result = workflow.create(candidate);
    }
    if (command === 'status') result = workflow.status(id);
    if (command === 'run') result = { state: await workflow.run(id) };
    if (command === 'approve' || command === 'reject') {
      result = { state: workflow.decide(id, gate, hash, command === 'approve', source) };
    }
    console.log(JSON.stringify(result, null, 2));
    if (result.state === 'stopped') process.exitCode = 1;
  } finally {
    workflow.close();
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
