import { createHash, randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';

const ID = /^[a-z][a-z0-9.-]{0,63}$/;
const settled = new Set(['succeeded', 'approved']);

export function digest(value) {
  return createHash('sha256').update(value).digest('hex');
}

export function releaseTasks(review, withNotes) {
  const approval = { id: 'release.approval', kind: 'approval', dependsOn: [review] };
  if (!withNotes) return [approval];
  const notes = { id: 'release.notes', kind: 'check', check: 'release-notes', dependsOn: [review] };
  return [notes, { ...approval, dependsOn: [notes.id] }];
}

export function hasReleaseNotes(plan) {
  return plan.tasks.some(task => task.id === 'release.notes');
}

export function validatePlan(plan, checkIds) {
  if (plan?.schemaVersion !== 1 || typeof plan.scenario !== 'string'
      || !Array.isArray(plan.tasks) || plan.tasks.length === 0 || plan.tasks.length > 100) {
    throw new Error('Expected a version 1 plan with a scenario and 1–100 tasks');
  }
  const tasks = new Map();
  for (const task of plan.tasks) {
    if (typeof task?.id !== 'string' || !ID.test(task.id) || tasks.has(task.id)
        || !Array.isArray(task.dependsOn) || new Set(task.dependsOn).size !== task.dependsOn.length) {
      throw new Error('Invalid or duplicate task ID or dependencies');
    }
    if (task.kind === 'check' ? !checkIds.has(task.check) : task.kind !== 'approval') {
      throw new Error('Unsupported task kind or check');
    }
    tasks.set(task.id, task);
  }
  const visiting = new Set();
  const visited = new Set();
  function visit(id) {
    if (visiting.has(id)) throw new Error('Dependency cycle');
    if (visited.has(id)) return;
    if (!tasks.has(id)) throw new Error('Unknown dependency');
    visiting.add(id);
    for (const dependency of tasks.get(id).dependsOn) visit(dependency);
    visiting.delete(id);
    visited.add(id);
  }
  for (const id of tasks.keys()) visit(id);
}

export class Workflow {
  constructor(path, checks) {
    this.checks = new Map(checks);
    this.db = new DatabaseSync(path);
    this.db.exec(`
      PRAGMA busy_timeout = 2000;
      PRAGMA journal_mode = WAL;
      CREATE TABLE IF NOT EXISTS runs (
        id TEXT PRIMARY KEY, revision TEXT NOT NULL, plan TEXT NOT NULL,
        states TEXT NOT NULL, owner TEXT
      ) STRICT;
      CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL, at TEXT NOT NULL,
        event TEXT NOT NULL, task TEXT, detail TEXT NOT NULL
      ) STRICT;
    `);
  }

  close() {
    this.db.close();
  }

  transaction(operation) {
    this.db.exec('BEGIN IMMEDIATE');
    try {
      const result = operation();
      this.db.exec('COMMIT');
      return result;
    } catch (error) {
      this.db.exec('ROLLBACK');
      throw error;
    }
  }

  event(id, event, task = null, detail = {}) {
    this.db.prepare('INSERT INTO events(run_id, at, event, task, detail) VALUES (?, ?, ?, ?, ?)')
      .run(id, new Date().toISOString(), event, task, JSON.stringify(detail));
  }

  create(plan) {
    validatePlan(plan, new Set(this.checks.keys()));
    const id = randomUUID();
    const encoded = JSON.stringify(plan);
    const revision = digest(encoded);
    return this.transaction(() => {
      const states = Object.fromEntries(plan.tasks.map(task => [task.id, { state: 'pending', attempts: 0 }]));
      this.db.prepare('INSERT INTO runs(id, revision, plan, states) VALUES (?, ?, ?, ?)')
        .run(id, revision, encoded, JSON.stringify(states));
      this.event(id, 'plan.created', null, { revision });
      return { id, revision };
    });
  }

  read(id) {
    const row = this.db.prepare('SELECT * FROM runs WHERE id = ?').get(id);
    if (!row) throw new Error('Unknown run');
    return { ...row, plan: JSON.parse(row.plan), states: JSON.parse(row.states) };
  }

  save(run) {
    this.db.prepare('UPDATE runs SET states = ?, owner = ? WHERE id = ?')
      .run(JSON.stringify(run.states), run.owner, run.id);
  }

  decide(id, taskId, subject, approve, source) {
    return this.transaction(() => {
      const run = this.read(id);
      if (run.owner) throw new Error('Wait for dispatch to finish before recording a decision');
      const gate = Object.hasOwn(run.states, taskId) ? run.states[taskId] : undefined;
      if (gate?.state !== 'awaiting_approval' || gate.subject !== subject) {
        throw new Error('The gate is not awaiting a decision for that subject');
      }
      if (['creation-rate-limit', 'url-expiration', 'basic-url-shortener'].includes(run.plan.scenario) && !source?.trim()) {
        throw new Error('Record the human decision source for this scenario');
      }
      if (run.plan.scenario === 'creation-rate-limit' && taskId === 'scope.clarify' && approve) {
        throw new Error('Use security-replan to record the selected scope');
      }
      gate.state = approve ? 'approved' : 'rejected';
      this.save(run);
      this.event(id, 'gate.' + gate.state, taskId, { subject, revision: run.revision, source });
      return gate.state;
    });
  }

  replan(id, plan, { gate, subject, source }) {
    validatePlan(plan, new Set(this.checks.keys()));
    return this.transaction(() => {
      const run = this.read(id);
      if (run.owner || run.states[gate]?.state !== 'awaiting_approval'
          || run.states[gate].subject !== subject || !source?.trim()) {
        throw new Error('The scope decision must match the waiting gate');
      }
      const before = new Map(run.plan.tasks.map(task => [task.id, task]));
      const encoded = JSON.stringify(plan);
      const revision = digest(encoded);
      if (run.revision === revision || run.plan.scenario !== plan.scenario) {
        throw new Error('Expected a changed plan for the same scenario');
      }
      const pending = () => ({ state: 'pending', attempts: 0 });
      const states = Object.fromEntries(plan.tasks.map(task => [task.id, pending()]));
      // Only root checks with byte-identical definitions are reusable in this slice.
      const carried = plan.tasks.filter(task => task.kind === 'check' && task.dependsOn.length === 0
        && run.states[task.id]?.state === 'succeeded'
        && JSON.stringify(task) === JSON.stringify(before.get(task.id)));
      const carriedIds = new Set(carried.map(task => task.id));
      for (const task of carried) states[task.id] = run.states[task.id];
      this.db.prepare('UPDATE runs SET plan = ?, revision = ?, states = ? WHERE id = ?')
        .run(encoded, revision, JSON.stringify(states), id);
      this.event(id, 'scope.selected', gate, {
        subject, revision: run.revision, source,
        proposal: run.states['scope.propose']?.evidence ?? [],
      });
      this.event(id, 'plan.revised', null, {
        from: run.revision, to: revision, priorPlan: run.plan,
        carried: [...carriedIds],
        invalidated: run.plan.tasks.filter(task => !carriedIds.has(task.id)).map(task => task.id),
      });
      return { id, revision, carried: [...carriedIds] };
    });
  }

  retryRestoredBrownfield(id) {
    return this.transaction(() => {
      const run = this.read(id);
      const task = run.states['validation.maven'];
      const failed = this.db.prepare(`SELECT detail FROM events WHERE run_id = ? AND task = ?
          AND event = 'attempt.failed' ORDER BY seq DESC LIMIT 1`).get(id, 'validation.maven');
      if (run.owner || run.plan.scenario !== 'url-expiration' || run.states['schema.approval']?.state !== 'approved'
          || task?.state !== 'failed' || task.attempts !== 1
          || !failed || JSON.parse(failed.detail).restored !== true) {
        throw new Error('One retry is available only after a verified brownfield restore');
      }
      task.state = 'pending';
      this.save(run);
      this.event(id, 'recovery.retry_authorized', 'validation.maven', { previousAttempt: task.attempts });
      return { state: 'pending' };
    });
  }

  retryGreenfield(id) {
    return this.transaction(() => {
      const run = this.read(id);
      const generate = run.states.generate;
      const sourceReview = run.states['source-review'];
      const maven = run.states.maven;
      if (run.owner || run.plan.scenario !== 'basic-url-shortener'
          || run.states['design.approval']?.state !== 'approved'
          || generate?.state !== 'succeeded' || sourceReview?.state !== 'succeeded'
          || maven?.state !== 'failed' || maven.attempts !== 1) {
        throw new Error('One greenfield repair is available after failed Maven verification');
      }
      this.event(id, 'recovery.greenfield_repair', 'generate',
        { original: generate.evidence, review: sourceReview.evidence, revision: run.revision });
      for (const task of [generate, sourceReview, maven]) task.state = 'pending';
      this.save(run);
      return { state: 'pending' };
    });
  }

  async run(id) {
    const owner = randomUUID();
    this.transaction(() => {
      const run = this.read(id);
      if (run.owner) throw new Error('Run is leased by another invocation or an interrupted process');
      run.owner = owner;
      this.save(run);
    });
    try {
      for (;;) {
        const run = this.read(id);
        const states = Object.values(run.states).map(task => task.state);
        if (states.includes('failed') || states.includes('rejected')) return 'stopped';
        if (states.every(state => settled.has(state))) return 'complete';
        if (states.includes('awaiting_approval')) return 'awaiting_approval';
        const ready = run.plan.tasks.filter(task => run.states[task.id].state === 'pending'
          && task.dependsOn.every(dep => settled.has(run.states[dep].state)));
        if (!ready.length) throw new Error('No eligible task');
        const gates = ready.filter(task => task.kind === 'approval');
        if (gates.length) {
          this.transaction(() => {
            for (const task of gates) {
              const subject = digest(JSON.stringify([run.revision, task.id, run.states]));
              Object.assign(run.states[task.id], { state: 'awaiting_approval', subject });
              this.event(id, 'gate.waiting', task.id, { subject });
            }
            this.save(run);
          });
          return 'awaiting_approval';
        }
        const batch = await Promise.allSettled(ready.slice(0, 2).map(task => this.check(id, task)));
        const rejected = batch.find(result => result.status === 'rejected');
        if (rejected) throw rejected.reason;
      }
    } finally {
      this.transaction(() => {
        const run = this.read(id);
        if (run.owner === owner) {
          run.owner = null;
          this.save(run);
        }
      });
    }
  }

  async check(id, task) {
    const { attempt, attemptId } = this.transaction(() => {
      const run = this.read(id);
      const progress = run.states[task.id];
      const attemptId = randomUUID();
      progress.attempts++;
      progress.state = 'running';
      this.save(run);
      this.event(id, 'attempt.started', task.id, { attemptId, attempt: progress.attempts });
      return { attempt: progress.attempts, attemptId };
    });
    let state = 'succeeded';
    let evidence;
    let detail = {};
    try {
      const run = this.read(id);
      const result = await this.checks.get(task.check)({
        id, task, attempt, attemptId, plan: run.plan, revision: run.revision, states: run.states,
      });
      evidence = Array.isArray(result) ? result : result?.evidence;
      detail = Array.isArray(result) ? {} : result?.detail ?? {};
      if (!Array.isArray(evidence) || evidence.length === 0 || evidence.some(item =>
        typeof item?.path !== 'string' || !/^[a-f0-9]{64}$/.test(item.sha256))) {
        throw new Error('Invalid check output');
      }
    } catch (error) {
      state = attempt === 1 && error?.code === 'EBUSY' && task.check !== 'security-apply'
        ? 'pending' : 'failed';
      detail = { reason: error?.code ?? 'INVALID_CHECK_OUTPUT' };
      if (error?.detail) Object.assign(detail, error.detail);
    }
    this.transaction(() => {
      const run = this.read(id);
      const progress = run.states[task.id];
      progress.state = state;
      if (state === 'succeeded') progress.evidence = evidence;
      this.save(run);
      this.event(id, 'attempt.' + (state === 'pending' ? 'retry' : state), task.id, { ...detail, attemptId, attempt });
    });
  }

  status(id) {
    const { revision, states } = this.read(id);
    const events = this.db.prepare('SELECT seq, at, event, task, detail FROM events WHERE run_id = ? ORDER BY seq')
      .all(id).map(event => ({ ...event, detail: JSON.parse(event.detail) }));
    return { id, revision, tasks: states, events };
  }
}
