const seconds = milliseconds => Math.round(milliseconds / 100) / 10;

function rate(matching, total) {
  return { matching, total, percent: total ? Math.round(matching * 1000 / total) / 10 : null };
}

function meanDuration(milliseconds) {
  const samples = milliseconds.length;
  const total = milliseconds.reduce((sum, duration) => sum + duration, 0);
  return { samples, meanSeconds: samples ? seconds(total / samples) : null };
}

function summarizeRun({ id, scenario, revision, tasks, events }) {
  const attempts = new Map();
  const openFailures = new Map();
  const recoveries = [];
  for (const { at, event, task, detail } of events) {
    if (event === 'attempt.started') {
      attempts.set(detail.attemptId, { id: detail.attemptId, task, attempt: detail.attempt, startedAt: at });
    } else if (event.startsWith('attempt.') && attempts.has(detail.attemptId)) {
      const record = attempts.get(detail.attemptId);
      Object.assign(record, { finishedAt: at, result: event.slice('attempt.'.length) });
      if (Number.isInteger(detail.exit)) record.exit = detail.exit;
      if (detail.restored === true) record.checkoutRestored = true;
    }
    if (event === 'attempt.failed' || event === 'attempt.retry') {
      if (!openFailures.has(task)) openFailures.set(task, Date.parse(at));
    }
    if (event === 'attempt.succeeded' && openFailures.has(task)) {
      recoveries.push(Date.parse(at) - openFailures.get(task));
      openFailures.delete(task);
    }
  }

  const created = events.find(({ event }) => event === 'plan.created');
  const release = events.findLast(({ event, task, detail }) => event === 'gate.approved'
    && task === 'release.approval' && detail.revision === revision);
  const states = Object.values(tasks).map(({ state }) => state);
  const stopped = states.includes('failed') || states.includes('rejected');
  const approved = release && states.every(state => state === 'approved' || state === 'succeeded');
  const maven = events.findLast(({ event, task, detail }) => event === 'attempt.succeeded'
    && (task === 'maven' || task === 'validation.maven') && detail.exit === 0 && tasks[task]?.state === 'succeeded');
  const validation = maven ? {
    unitTests: maven.detail.unitTests,
    integrationTests: maven.detail.integrationTests,
    exit: maven.detail.exit,
    report: tasks[maven.task].evidence[0],
  } : null;
  const latency = created && approved ? Date.parse(release.at) - Date.parse(created.at) : null;
  const record = {
    id, scenario, revision,
    outcome: approved ? 'release-approved' : stopped ? 'stopped' : 'in-progress',
    liveCodexTasks: [...new Set(events.filter(({ event, detail }) => event === 'attempt.succeeded'
      && detail.adapter === 'codex-cli').map(({ task }) => task))],
    attempts: [...attempts.values()],
    approvals: events.filter(({ event }) => event === 'gate.approved' || event === 'scope.selected')
      .map(({ event, task, at, detail }) => ({ event, task, at, revision: detail.revision, subject: detail.subject })),
    replans: events.filter(({ event }) => event === 'plan.revised')
      .map(({ at, detail }) => ({ at, from: detail.from, to: detail.to, carried: detail.carried, invalidated: detail.invalidated })),
    validation,
    retried: events.some(({ event, detail }) => event === 'attempt.started' && detail.attempt > 1),
    checkoutRestored: events.some(({ event, detail }) => event === 'attempt.failed' && detail.restored === true),
    recoveredIncidents: recoveries.length,
    releaseLatencySeconds: latency === null ? null : seconds(latency),
  };
  return { record, recoveries, latency };
}

// Use recorded coordinator events and export only fields needed for review.
export function reportRuns(runs) {
  const summaries = runs.map(summarizeRun);
  const records = summaries.map(({ record }) => record);
  const approved = records.filter(({ outcome }) => outcome === 'release-approved').length;
  const terminal = records.filter(({ outcome }) => outcome !== 'in-progress').length;
  return {
    metrics: {
      releaseSuccess: rate(approved, terminal),
      runRetryFrequency: rate(records.filter(({ retried }) => retried).length, records.length),
      verifiedCheckoutRollbackFrequency: rate(records.filter(({ checkoutRestored }) => checkoutRestored).length, records.length),
      timeToRecovery: meanDuration(summaries.flatMap(({ recoveries }) => recoveries)),
      endToEndReleaseLatency: meanDuration(summaries.map(({ latency }) => latency).filter(latency => latency !== null)),
    },
    runs: records,
  };
}
