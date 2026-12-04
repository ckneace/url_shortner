import { mkdir, lstat, readFile, realpath } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { brownfieldChecks, brownfieldPlan } from './brownfield.mjs';
import { greenfieldChecks, greenfieldPlan } from './greenfield.mjs';
import { reportRuns } from './report.mjs';
import { runArtifacts, securityChecks, securityPlan } from './security.mjs';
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
const releaseDocumentation = checkFiles(['README.md', 'SYSTEM_DESIGN.md', 'ORCHESTRATION.md', 'ENGINEERING_SUMMARY.md']);
const { artifact, evidence } = runArtifacts(statePath);
async function releaseNotes(context) {
  const [reviewTask] = context.task.dependsOn;
  const [testTask] = context.plan.tasks.find(task => task.id === reviewTask).dependsOn;
  const tests = await evidence(context, testTask, 'verification.json');
  const review = await evidence(context, reviewTask, 'review.json');
  if (tests.exit !== 0 || review.disposition !== 'pass') throw new Error('Release requires passing verification and review');
  return await artifact(context, 'release-notes.json', {
    scenario: context.plan.scenario,
    revision: context.revision,
    validation: { unitTests: tests.unitTests, integrationTests: tests.integrationTests, exit: tests.exit },
    review: review.disposition,
    verificationEvidence: context.states[testTask].evidence[0],
    reviewEvidence: context.states[reviewTask].evidence[0],
    documentation: await releaseDocumentation(),
  });
}
const checks = new Map([
  ['design-files', checkFiles(['AGENTS.md', 'SYSTEM_DESIGN.md', 'ORCHESTRATION.md'])],
  ['service-files', checkFiles(['pom.xml', 'src/main/resources/db/migration/V1__create_url_mappings.sql'])],
  ['setup-file', checkFiles(['README.md'])],
  ['release-notes', releaseNotes],
  ...securityChecks(root, statePath),
  ...brownfieldChecks(root, statePath),
  ...greenfieldChecks(root, statePath),
]);

const [command, ...args] = process.argv.slice(2);
const [id, gate, hash, source] = args;
const demoScenarios = new Set(['creation-rate-limit', 'url-expiration', 'basic-url-shortener']);
const usage = 'Usage: node orchestrator/cli.mjs greenfield-start | greenfield-retry <id> | brownfield-start [prior-run-id] | brownfield-retry <id> | security-start | security-replan <id> <clarification-subject> <human-source>\n'
  + '   or: plan <file> | run <id> | status <id> | report <demo-run-id> [demo-run-id ...] | approve|reject <id> <gate> <subject> [human-source]';
try {
  if (!['security-start', 'brownfield-start', 'greenfield-start'].includes(command) && (!id
      || !['plan', 'run', 'status', 'report', 'approve', 'reject', 'security-replan', 'brownfield-retry', 'greenfield-retry'].includes(command)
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
    if (command === 'greenfield-start') result = workflow.create(greenfieldPlan(true));
    if (command === 'greenfield-retry') {
      if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)) throw new Error('Expected a greenfield run ID');
      const diagnostic = resolve(statePath, id, 'compile-diagnostic.json');
      if (await realpath(diagnostic) !== diagnostic) throw new Error('Expected the scoped compiler diagnostic');
      result = workflow.retryGreenfield(id);
    }
    if (command === 'security-start') result = workflow.create(securityPlan());
    if (command === 'brownfield-start') result = workflow.create(brownfieldPlan(id, true));
    if (command === 'brownfield-retry') result = workflow.retryRestoredBrownfield(id);
    if (command === 'security-replan') {
      result = workflow.replan(id, securityPlan(true, true), { gate: 'scope.clarify', subject: gate, source: hash });
    }
    if (command === 'plan') {
      const candidate = JSON.parse(await readFile(id, 'utf8'));
      if (demoScenarios.has(candidate?.scenario)
          || candidate?.tasks?.some(task => typeof task?.check === 'string' && /^(security|brownfield|greenfield)-/.test(task.check))) {
        throw new Error('Use the built-in start command for the gated scenario');
      }
      result = workflow.create(candidate);
    }
    if (command === 'status') result = workflow.status(id);
    if (command === 'report') {
      result = reportRuns([...new Set(args)].map(runId => {
        const { plan } = workflow.read(runId);
        if (!demoScenarios.has(plan.scenario)) throw new Error('Report requires built-in demo run IDs');
        return { ...workflow.status(runId), scenario: plan.scenario };
      }));
    }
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
