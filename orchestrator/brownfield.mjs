import { lstat, mkdir, readFile, realpath } from 'node:fs/promises';
import { dirname, join } from 'node:path';

import { codexTask } from './codex.mjs';
import { copyProjectFile, git, mavenTestEnv, runArtifacts, snapshotFiles, sourceFiles, verifyMaven } from './security.mjs';
import { digest, hasReleaseNotes, releaseTasks } from './workflow.mjs';

const migrationDir = 'src/main/resources/db/migration/';
const preExpirationRef = '8fa28e3b68a9585a1a5b1dafe154dba88eb17c64';
const initialMigration = migrationDir + 'V1__create_url_mappings.sql';
export const expirationMigration = migrationDir + 'V2__add_url_expiration.sql';
const migration = 'ALTER TABLE url_mappings ADD COLUMN expires_at TIMESTAMPTZ;\n';
const securityProfile = 'src/main/resources/application-security-demo.properties';
const base = 'src/main/java/com/example/urlshortener/';
const changed = [
  expirationMigration,
  ...['controller/ApiExceptionHandler', 'controller/ApiProblem', 'controller/UrlController', 'controller/UrlRequestBodyReader',
    'model/CreateUrlRequest', 'model/CreatedUrl', 'repository/JdbcUrlRepository', 'repository/UrlRepository',
    'service/UrlService', 'service/UrlServiceException'].map(name => base + name + '.java'),
  'src/test/java/com/example/urlshortener/UrlApiIT.java',
  'src/test/java/com/example/urlshortener/service/UrlServiceTest.java',
];
const acceptance = [
  'migratesLegacyLinkAndPreservesAnalytics',
  'expiresLinksWithoutIncrementingAnalytics',
  'rejectsInvalidExpirationAndKeepsNoExpirationShape',
];
const str = { type: 'string' };
const policy = {
  create: 'expiresAt may be null or omitted. A supplied value must be a future ISO 8601 timestamp with an offset.',
  output: 'Return normalized UTC expiresAt only when supplied.',
  redirect: 'Return 410 without Location or a count increment when expires_at is at or before statement time.',
  legacy: 'Preserve existing mappings and counts. Existing rows have null expires_at.',
  analytics: 'Expired links retain read-only analytics. Unknown codes still return 404.',
};

export function brownfieldPlan(baselineRun, withNotes = false) {
  if (baselineRun && !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(baselineRun)) {
    throw new Error('Expected a saved brownfield run ID');
  }
  return {
    schemaVersion: 1,
    scenario: 'url-expiration',
    ...(baselineRun ? { baselineRun } : {}),
    policy, migrationSha256: digest(migration),
    tasks: [
      { id: 'baseline.snapshot', kind: 'check', check: 'brownfield-baseline', dependsOn: [] },
      { id: 'schema.propose', kind: 'check', check: 'brownfield-review', dependsOn: ['baseline.snapshot'] },
      { id: 'schema.approval', kind: 'approval', dependsOn: ['schema.propose'] },
      { id: 'validation.maven', kind: 'check', check: 'brownfield-verify', dependsOn: ['schema.approval'] },
      { id: 'validation.review', kind: 'check', check: 'brownfield-validator', dependsOn: ['validation.maven'] },
      ...releaseTasks('validation.review', withNotes),
    ],
  };
}

export function brownfieldChecks(root, stateDir, agent = codexTask) {
  const { artifact, evidence } = runArtifacts(stateDir);
  const checkout = context => join(stateDir, context.id, 'checkout');
  return [
    ['brownfield-baseline', async context => {
      const cwd = checkout(context);
      const snapshot = context.plan.baselineRun
        ? await restoreBaseline(stateDir, cwd, context.plan.baselineRun)
        : await captureBaseline(root, cwd);
      return { evidence: await artifact(context, 'baseline.json', snapshot), detail: snapshot };
    }],
    ['brownfield-review', async context => {
      const snapshot = await evidence(context, 'baseline.snapshot', 'baseline.json');
      const paths = [initialMigration, ...['controller/UrlController', 'service/UrlService', 'repository/JdbcUrlRepository']
        .map(name => base + name + '.java')];
      const sources = await Promise.all(paths.map(async path => [path,
        await git(checkout(context), 'show', snapshot.commit + ':' + path)]));
      const result = await agent(root, 'planner', {
        scenario: 'brownfield link expiration',
        current: Object.fromEntries(sources),
        proposed: { policy, migration, affectedPaths: changed },
        verify: acceptance,
      }, { impact: str, migrationRisk: str, acceptance: str });
      return { evidence: await artifact(context, 'schema-review.json', { policy, migration, ...result.value }),
        detail: result.detail };
    }],
    ['brownfield-verify', async context => {
      if (JSON.stringify(context.plan) !== JSON.stringify(brownfieldPlan(context.plan.baselineRun, hasReleaseNotes(context.plan)))
          || context.states['schema.approval']?.state !== 'approved') {
        throw Object.assign(new Error('The migration requires explicit approval'), { code: 'SCHEMA_NOT_APPROVED' });
      }
      mavenTestEnv();
      const snapshot = await evidence(context, 'baseline.snapshot', 'baseline.json');
      await evidence(context, 'schema.propose', 'schema-review.json');
      const cwd = checkout(context);
      if (await realpath(cwd) !== cwd || await git(cwd, 'rev-parse', 'HEAD^{tree}') !== snapshot.tree
          || await git(cwd, 'status', '--porcelain', '--untracked-files=all')
          || await readFile(join(root, expirationMigration), 'utf8') !== migration) {
        throw new Error('Expected approved migration and clean baseline');
      }
      for (const file of changed) await copyProjectFile(root, cwd, file);
      await git(cwd, 'add', '--', ...changed);
      await git(cwd, 'commit', '-qm', 'Apply approved expiration migration and use cases');
      const candidate = await git(cwd, 'rev-parse', 'HEAD');
      try {
        const report = await verifyMaven(cwd, [...acceptance, 'securityDemoLimitsCreationOnlyAndLeavesBaselineUnlimited']);
        const detail = { ...report, accepted: acceptance, candidate };
        return { evidence: await artifact(context, 'verification.json', detail), detail };
      } catch (error) {
        await git(cwd, 'revert', '--no-edit', candidate);
        const restored = await git(cwd, 'rev-parse', 'HEAD^{tree}') === snapshot.tree
          && !await git(cwd, 'status', '--porcelain', '--untracked-files=all');
        throw Object.assign(new Error('Expiration verification failed'), {
          code: 'BROWNFIELD_VALIDATION_FAILED', detail: { ...error.detail, restored },
        });
      }
    }],
    ['brownfield-validator', async context => {
      const report = await evidence(context, 'validation.maven', 'verification.json');
      const result = await agent(root, 'validator', { scenario: 'brownfield link expiration', policy, evidence: report },
        { disposition: { ...str, enum: ['pass', 'concern'] }, supportingChecks: str, limitation: str });
      if (result.value.disposition !== 'pass') {
        await artifact(context, 'review.json', result.value);
        throw Object.assign(new Error('Validator raised a concern'), { code: 'REVIEW_CONCERN', detail: result.detail });
      }
      return { evidence: await artifact(context, 'review.json', result.value), detail: result.detail };
    }],
  ];
}

async function captureBaseline(root, cwd) {
  const migrated = await lstat(join(root, expirationMigration)).catch(error => {
    if (error.code !== 'ENOENT') throw error;
  });
  if (migrated) return checkoutBaseline(root, cwd, preExpirationRef);
  return snapshotFiles(root, cwd, [...sourceFiles, securityProfile],
    'brownfield-demo', 'Snapshot service before link expiration');
}

async function restoreBaseline(stateDir, cwd, runId) {
  const saved = join(stateDir, runId);
  const previousCheckout = join(saved, 'checkout');
  if (await realpath(previousCheckout) !== previousCheckout) throw new Error('Invalid baseline checkout');
  const snapshot = JSON.parse(await readFile(join(saved, 'baseline.json'), 'utf8'));
  if (typeof snapshot.tree !== 'string') throw new Error('Missing saved baseline tree');
  return checkoutBaseline(previousCheckout, cwd, snapshot.commit, snapshot.tree);
}

async function checkoutBaseline(source, cwd, commit, expectedTree) {
  if (!/^[a-f0-9]{40}$/.test(commit)) throw new Error('Invalid baseline commit');
  const tree = await git(source, 'rev-parse', commit + '^{tree}');
  if ((expectedTree && tree !== expectedTree)
      || (await git(source, 'ls-tree', '-r', '--name-only', commit))
        .split('\n').includes(expirationMigration)) {
    throw new Error('Expected a verified pre-expiration snapshot');
  }
  await mkdir(dirname(cwd), { recursive: true, mode: 0o700 });
  if (await realpath(dirname(cwd)) !== dirname(cwd)) throw new Error('Invalid run directory');
  await mkdir(cwd, { mode: 0o700 });
  await git(cwd, 'init', '-q', '-b', 'brownfield-demo');
  await git(cwd, 'fetch', '--no-tags', source, commit);
  await git(cwd, 'checkout', '-B', 'brownfield-demo', 'FETCH_HEAD');
  return { commit, tree };
}
