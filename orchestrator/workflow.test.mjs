import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

import { brownfieldChecks, brownfieldPlan } from './brownfield.mjs';
import { greenfieldChecks, greenfieldPlan } from './greenfield.mjs';
import { reportRuns } from './report.mjs';
import { securityChecks, securityPlan } from './security.mjs';
import { digest, releaseTasks, validatePlan, Workflow } from './workflow.mjs';

const check = (id, dependsOn = [], name = id) => ({ id, kind: 'check', check: name, dependsOn });
const gate = (id, dependsOn) => ({ id, kind: 'approval', dependsOn });
const plan = (...tasks) => ({ schemaVersion: 1, scenario: 'test', tasks });
const artifact = [{ path: 'example.md', sha256: digest('example') }];

test('rejects unknown dependencies, cycles, duplicate IDs and unknown checks', () => {
  const known = new Set(['a', 'b']);
  assert.throws(() => validatePlan(plan(check('a', ['unknown'])), known), /Unknown dependency/);
  assert.throws(() => validatePlan(plan(check('a', ['b']), check('b', ['a'])), known), /cycle/);
  assert.throws(() => validatePlan(plan(check('a'), check('a')), known), /duplicate/);
  assert.throws(() => validatePlan(plan(check('missing')), known), /Unsupported/);
});

test('overlaps independent checks and waits for both before the join', async () => {
  const starts = [];
  const slow = Promise.withResolvers();
  const workflow = new Workflow(':memory:', [
    ['a', async () => {
      starts.push('a');
      await slow.promise;
      return artifact;
    }],
    ['b', () => {
      starts.push('b');
      return artifact;
    }],
    ['join', () => {
      starts.push('join');
      return artifact;
    }],
  ]);
  try {
    const { id } = workflow.create(plan(check('a'), check('b'), check('join', ['a', 'b'])));
    const dispatch = workflow.run(id);
    assert.deepEqual(starts, ['a', 'b']);
    await assert.rejects(workflow.run(id), /leased/);
    assert.equal(workflow.status(id).tasks.join.state, 'pending');
    slow.resolve();
    assert.equal(await dispatch, 'complete');
    assert.deepEqual(starts, ['a', 'b', 'join']);
  } finally {
    workflow.close();
  }
});

test('approval survives reopening state and requires the exact subject', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'shortener-workflow-test-'));
  const database = join(directory, 'state.db');
  const checks = [['a', () => artifact]];
  let workflow = new Workflow(database, checks);
  try {
    const { id } = workflow.create(plan(check('a'), gate('design', ['a']), check('after', ['design'], 'a')));
    assert.equal(await workflow.run(id), 'awaiting_approval');
    const subject = workflow.status(id).tasks.design.subject;
    workflow.close();
    workflow = new Workflow(database, checks);
    assert.equal(await workflow.run(id), 'awaiting_approval');
    assert.throws(() => workflow.decide(id, 'design', 'wrong', true), /not awaiting/);
    assert.equal(workflow.status(id).tasks.after.attempts, 0);
    assert.equal(workflow.decide(id, 'design', subject, true), 'approved');
    assert.equal(await workflow.run(id), 'complete');
    assert.ok(workflow.status(id).events.some(event => event.event === 'gate.approved'));
  } finally {
    workflow.close();
    rmSync(directory, { recursive: true });
  }
});

test('rejecting a gate blocks dependent tasks', async () => {
  const workflow = new Workflow(':memory:', [['a', () => artifact]]);
  try {
    const { id } = workflow.create(plan(gate('design', []), check('a', ['design'])));
    assert.equal(await workflow.run(id), 'awaiting_approval');
    assert.equal(workflow.decide(id, 'design', workflow.status(id).tasks.design.subject, false), 'rejected');
    assert.equal(await workflow.run(id), 'stopped');
    assert.equal(workflow.status(id).tasks.a.attempts, 0);
  } finally {
    workflow.close();
  }
});

test('retries one transient check and validates its result', async () => {
  let count = 0;
  const workflow = new Workflow(':memory:', [['a', () => {
    if (++count === 1) throw Object.assign(new Error('Busy'), { code: 'EBUSY' });
    return artifact;
  }]]);
  try {
    const { id } = workflow.create(plan(check('a')));
    assert.equal(await workflow.run(id), 'complete');
    assert.equal(workflow.status(id).tasks.a.attempts, 2);
    assert.deepEqual(workflow.status(id).tasks.a.evidence, artifact);
  } finally {
    workflow.close();
  }
});

test('failed evidence and exhausted retries stop downstream dispatch', async () => {
  for (const [runCheck, attempts] of [
    [() => [], 1],
    [() => { throw Object.assign(new Error('Busy'), { code: 'EBUSY' }); }, 2],
  ]) {
    const workflow = new Workflow(':memory:', [['a', runCheck]]);
    try {
      const { id } = workflow.create(plan(check('a'), gate('followup', ['a'])));
      assert.equal(await workflow.run(id), 'stopped');
      assert.equal(workflow.status(id).tasks.a.attempts, attempts);
      assert.equal(workflow.status(id).tasks.followup.state, 'pending');
    } finally {
      workflow.close();
    }
  }
});

test('a human scope decision revises the plan, carries the baseline and requires fresh approval', async () => {
  const workflow = new Workflow(':memory:', [['snapshot', () => artifact], ['proposal', () => artifact]]);
  try {
    const initial = plan(check('baseline', [], 'snapshot'), check('discovery', [], 'proposal'),
      gate('clarify', ['baseline', 'discovery']));
    const revised = plan(check('baseline', [], 'snapshot'), check('candidate', ['baseline'], 'proposal'),
      gate('design', ['candidate']), check('apply', ['design'], 'proposal'));
    const { id, revision } = workflow.create(initial);
    assert.equal(await workflow.run(id), 'awaiting_approval');
    const subject = workflow.status(id).tasks.clarify.subject;
    assert.throws(() => workflow.replan(id, revised, { gate: 'clarify', subject, source: '' }), /scope decision/);
    const updated = workflow.replan(id, revised, { gate: 'clarify', subject, source: 'Simulated test choice' });
    assert.notEqual(updated.revision, revision);
    assert.deepEqual(updated.carried, ['baseline']);
    assert.equal(await workflow.run(id), 'awaiting_approval');
    assert.equal(workflow.status(id).tasks.baseline.attempts, 1);
    assert.equal(workflow.status(id).tasks.apply.attempts, 0);
    assert.throws(() => workflow.decide(id, 'design', subject, true), /not awaiting/);
    assert.deepEqual(workflow.status(id).events.find(event => event.event === 'plan.revised').detail.invalidated,
      ['discovery', 'clarify']);
  } finally {
    workflow.close();
  }
});

test('security checks forbid a proposer or writer from skipping the design approval', async () => {
  const checks = new Map(securityChecks('/unused', '/unused', () => assert.fail('Agent must not run')));
  for (const operation of ['security-config', 'security-apply', 'security-maven']) {
    await assert.rejects(checks.get(operation)({ plan: securityPlan(true), states: {} }),
      { code: 'DESIGN_NOT_APPROVED' });
  }
});

test('brownfield validation refuses to apply a migration before schema approval', async () => {
  const checks = new Map(brownfieldChecks('/unused', '/unused', () => assert.fail('Agent must not run')));
  await assert.rejects(checks.get('brownfield-verify')({ plan: brownfieldPlan(), states: {} }),
    { code: 'SCHEMA_NOT_APPROVED' });
});

test('greenfield generation and Maven cannot bypass the reviewed design', async () => {
  const checks = new Map(greenfieldChecks('/unused', '/unused', () => assert.fail('Agent must not run')));
  for (const step of ['greenfield-generate', 'greenfield-maven']) {
    await assert.rejects(checks.get(step)({ plan: greenfieldPlan(), states: {} }),
      { code: 'DESIGN_NOT_APPROVED' });
  }
});

test('greenfield repairs re-review the candidate and stop after one retry', async () => {
  const workflow = new Workflow(':memory:', [
    ['draft', () => artifact], ['source', () => artifact], ['tests', () => []],
  ]);
  try {
    const initial = { ...plan(gate('design.approval', []), check('generate', ['design.approval'], 'draft'),
      check('source-review', ['generate'], 'source'), check('maven', ['source-review'], 'tests')),
    scenario: 'basic-url-shortener' };
    const { id } = workflow.create(initial);
    assert.throws(() => workflow.retryGreenfield(id), /failed Maven verification/);
    assert.equal(await workflow.run(id), 'awaiting_approval');
    const subject = workflow.status(id).tasks['design.approval'].subject;
    workflow.decide(id, 'design.approval', subject, true, 'Simulated test approval');
    assert.equal(await workflow.run(id), 'stopped');
    assert.equal(workflow.retryGreenfield(id).state, 'pending');
    assert.equal(await workflow.run(id), 'stopped');
    assert.equal(workflow.status(id).tasks['source-review'].attempts, 2);
    assert.throws(() => workflow.retryGreenfield(id), /failed Maven verification/);
  } finally {
    workflow.close();
  }
});

test('brownfield retry requires verified restoration and remains bounded', async () => {
  const workflow = new Workflow(':memory:', [['verify', () => {
    throw Object.assign(new Error('Validation failed'), { detail: { restored: true } });
  }]]);
  try {
    const initial = { ...plan(gate('schema.approval', []),
      check('validation.maven', ['schema.approval'], 'verify')), scenario: 'url-expiration' };
    const { id } = workflow.create(initial);
    assert.throws(() => workflow.retryRestoredBrownfield(id), /verified brownfield restore/);
    assert.equal(await workflow.run(id), 'awaiting_approval');
    const subject = workflow.status(id).tasks['schema.approval'].subject;
    workflow.decide(id, 'schema.approval', subject, true, 'Simulated test approval');
    assert.equal(await workflow.run(id), 'stopped');
    assert.equal(workflow.retryRestoredBrownfield(id).state, 'pending');
    assert.equal(await workflow.run(id), 'stopped');
    assert.throws(() => workflow.retryRestoredBrownfield(id), /verified brownfield restore/);
  } finally {
    workflow.close();
  }
});

test('release waits for documentation evidence in each new demo plan', async () => {
  for (const demo of [greenfieldPlan(true), brownfieldPlan(undefined, true), securityPlan(true, true)]) {
    const review = demo.scenario === 'basic-url-shortener' ? 'review' : 'validation.review';
    assert.deepEqual(demo.tasks.slice(-2), [
      check('release.notes', [review], 'release-notes'), gate('release.approval', ['release.notes']),
    ]);
  }
  const workflow = new Workflow(':memory:', [['review', () => artifact], ['release-notes', () => []]]);
  try {
    const { id } = workflow.create(plan(check('review'), ...releaseTasks('review', true)));
    assert.equal(await workflow.run(id), 'stopped');
    assert.equal(workflow.status(id).tasks['release.approval'].state, 'pending');
  } finally {
    workflow.close();
  }
});

test('metrics use terminal runs and measured recoveries without exporting raw details', () => {
  const event = (second, event, task, detail = {}) => ({ at: new Date(second * 1000).toISOString(), event, task, detail });
  const revision = digest('revision');
  const run = { id: 'demo', revision, scenario: 'url-expiration', tasks: {
    'validation.maven': { state: 'succeeded', evidence: artifact }, 'release.approval': { state: 'approved' },
  }, events: [
    event(1, 'plan.created'),
    event(2, 'attempt.failed', 'validation.maven', { restored: true, logs: 'private log' }),
    event(3, 'attempt.started', 'validation.maven', { attempt: 2 }),
    event(7, 'attempt.succeeded', 'validation.maven', { exit: 0, unitTests: 1, integrationTests: 2 }),
    event(11, 'gate.approved', 'release.approval', { revision, subject: 'subject', source: 'private decision' }),
  ] };
  const waiting = { ...run, id: 'waiting', tasks: { 'release.approval': { state: 'awaiting_approval' } }, events: [] };
  const stopped = { ...waiting, id: 'stopped', tasks: { 'validation.maven': { state: 'failed' } } };
  const result = reportRuns([run, waiting, stopped]);
  assert.deepEqual(result.metrics, {
    releaseSuccess: { matching: 1, total: 2, percent: 50 },
    runRetryFrequency: { matching: 1, total: 3, percent: 33.3 },
    verifiedCheckoutRollbackFrequency: { matching: 1, total: 3, percent: 33.3 },
    timeToRecovery: { samples: 1, meanSeconds: 5 },
    endToEndReleaseLatency: { samples: 1, meanSeconds: 10 },
  });
  assert.equal(result.runs[0].validation.integrationTests, 2);
  assert.doesNotMatch(JSON.stringify(result), /private (?:log|decision)/);
  assert.deepEqual(reportRuns([waiting]).metrics.timeToRecovery, { samples: 0, meanSeconds: null });
});
