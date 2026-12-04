import { copyFile, lstat, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';

import { codexTask } from './codex.mjs';
import { hostEnv, runProcess } from './process.mjs';
import { digest, hasReleaseNotes, releaseTasks } from './workflow.mjs';

const profilePath = 'src/main/resources/application-security-demo.properties';
const main = 'src/main/java/com/example/urlshortener/';
const test = 'src/test/java/com/example/urlshortener/';
const unitSuites = ['FixedWindowRateLimiterTest', 'ShortCodeGeneratorTest', 'UrlServiceTest', 'UrlValidatorTest'];
export const sourceFiles = [
  '.gitignore', 'pom.xml', 'src/main/resources/application.properties',
  'src/main/resources/db/migration/V1__create_url_mappings.sql',
  ...[
    'Application',
    'controller/ApiExceptionHandler', 'controller/ApiProblem', 'controller/CreationRateLimitFilter',
    'controller/RequestLoggingFilter', 'controller/UrlController', 'controller/UrlRequestBodyReader',
    'model/ApiErrorResponse', 'model/CreatedUrl', 'model/UrlAnalytics',
    'repository/JdbcUrlRepository', 'repository/UrlRepository',
    'service/FixedWindowRateLimiter', 'service/ShortCodeGenerator', 'service/UrlService',
    'service/UrlServiceException', 'service/UrlValidator',
  ].map(file => main + file + '.java'),
  ...unitSuites.map(suite => test + 'service/' + suite + '.java'),
  test + 'UrlApiIT.java',
];
const scope = Object.freeze({ endpoint: 'POST /api/urls', attempts: 10, windowSeconds: 60 });
const check = (id, check, ...dependsOn) => ({ id, kind: 'check', check, dependsOn });
const gate = (id, ...dependsOn) => ({ id, kind: 'approval', dependsOn });
const baseline = check('baseline.snapshot', 'security-baseline');
const scenarios = ['creation-limit', 'analytics-access', 'destination-review'];

export function securityPlan(revised = false, withNotes = false) {
  return {
    schemaVersion: 1,
    scenario: 'creation-rate-limit',
    ...(revised ? { scope } : { request: 'Make the URL shortener more secure' }),
    tasks: revised ? [
      baseline,
      check('plan.refine', 'security-plan', 'baseline.snapshot'),
      gate('design.approval', 'plan.refine'),
      check('config.propose', 'security-config', 'design.approval'),
      check('config.apply', 'security-apply', 'config.propose'),
      check('validation.maven', 'security-maven', 'config.apply'),
      check('validation.review', 'security-review', 'validation.maven'),
      ...releaseTasks('validation.review', withNotes),
    ] : [
      baseline,
      check('scope.propose', 'security-discovery'),
      gate('scope.clarify', 'baseline.snapshot', 'scope.propose'),
    ],
  };
}

const str = { type: 'string' };
const int = { type: 'integer' };
const enumOf = values => ({ type: 'string', enum: values });
const list = items => ({ type: 'array', items });
const testChecks = ['creation-429', 'retry-after', 'redirect-unchanged', 'analytics-unchanged', 'baseline-unlimited'];

export function runArtifacts(stateDir) {
  const runDir = context => join(stateDir, context.id);
  async function artifact(context, name, value) {
    const data = JSON.stringify(value, null, 2) + '\n';
    const path = join(runDir(context), name);
    await mkdir(runDir(context), { recursive: true, mode: 0o700 });
    if (await realpath(runDir(context)) !== runDir(context)) throw new Error('Invalid run directory');
    await writeFile(path, data, { flag: 'wx', mode: 0o600 });
    return [{ path: context.id + '/' + name, sha256: digest(data) }];
  }
  async function evidence(context, task, file) {
    const entry = context.states[task]?.evidence?.[0];
    const name = context.id + '/' + file;
    if (entry?.path !== name) throw new Error('Missing upstream evidence');
    const path = join(stateDir, name);
    if (await realpath(path) !== path) throw new Error('Invalid artifact location');
    const data = await readFile(path, 'utf8');
    if (digest(data) !== entry.sha256) throw new Error('Upstream evidence hash does not match');
    return JSON.parse(data);
  }
  return { artifact, evidence };
}

export function securityChecks(root, stateDir, agent = codexTask) {
  const checkout = context => join(stateDir, context.id, 'checkout');
  const { artifact, evidence } = runArtifacts(stateDir);
  async function live(context, role, name, input, schema, accept = () => true) {
    const { value, detail } = await agent(root, role, input, schema);
    if (!accept(value)) {
      throw Object.assign(new Error('Agent output is outside the approved scope'), {
        code: 'CODEX_SCOPE', detail,
      });
    }
    return { evidence: await artifact(context, name, value), detail };
  }

  return [
    ['security-baseline', async context => {
      const cwd = checkout(context);
      const snapshot = await snapshotFiles(root, cwd, [
        ...sourceFiles,
        main + 'model/CreateUrlRequest.java',
        'src/main/resources/db/migration/V2__add_url_expiration.sql',
      ], 'security-demo',
        'Snapshot the local service with the creation limit disabled');
      return { evidence: await artifact(context, 'baseline.json', snapshot), detail: snapshot };
    }],
    ['security-discovery', context => live(context, 'planner', 'discovery.json',
      { scenario: 'ambiguous security request', request: context.plan.request, choices: scenarios, localOnly: true },
      { clarification: str, choices: list(enumOf(scenarios)), tradeoffs: str },
      value => new Set(value.choices).size === scenarios.length)],
    ['security-plan', context => live(context, 'planner', 'revised-plan.json',
      { scenario: 'revised security request', selected: scope, authentication: 'excluded', checks: testChecks,
        proposedSteps: ['enable profile configuration', 'run Maven verification', 'review evidence'] },
      { rationale: str, checks: list(enumOf(testChecks)), limitation: str },
      value => new Set(value.checks).size === testChecks.length)],
    ['security-config', async context => {
      requireDesignApproval(context);
      const proposal = await evidence(context, 'plan.refine', 'revised-plan.json');
      return live(context, 'developer', 'proposed-configuration.json',
        { approved: scope, plannedChecks: proposal.checks, profile: 'security-demo' },
        { endpoint: enumOf([scope.endpoint]), attempts: int, windowSeconds: int, rationale: str },
        approvedConfig);
    }],
    ['security-apply', async context => {
      requireDesignApproval(context);
      mavenTestEnv();
      const proposal = await evidence(context, 'config.propose', 'proposed-configuration.json');
      const snapshot = await evidence(context, 'baseline.snapshot', 'baseline.json');
      const cwd = checkout(context);
      if (!approvedConfig(proposal) || await realpath(cwd) !== cwd
          || await git(cwd, 'rev-parse', 'HEAD') !== snapshot.commit
          || await git(cwd, 'status', '--porcelain', '--untracked-files=all')) {
        throw new Error('Expected the clean baseline and approved configuration');
      }
      const data = [
        'shortener.creation-limit.enabled=true',
        'shortener.creation-limit.attempts=' + proposal.attempts,
        'shortener.creation-limit.window-seconds=' + proposal.windowSeconds,
        '',
      ].join('\n');
      await writeFile(join(cwd, profilePath), data, { flag: 'wx' });
      await git(cwd, 'add', '--', profilePath);
      await git(cwd, 'commit', '-qm', 'Enable the approved creation-only rate limit');
      const change = { commit: await git(cwd, 'rev-parse', 'HEAD'), path: profilePath, sha256: digest(data) };
      return { evidence: await artifact(context, 'applied.json', change), detail: change };
    }],
    ['security-maven', async context => {
      requireDesignApproval(context);
      const cwd = checkout(context);
      const change = await evidence(context, 'config.apply', 'applied.json');
      const snapshot = await evidence(context, 'baseline.snapshot', 'baseline.json');
      if (await realpath(cwd) !== cwd || await git(cwd, 'rev-parse', 'HEAD') !== change.commit
          || await git(cwd, 'status', '--porcelain', '--untracked-files=all')
          || digest(await readFile(join(cwd, profilePath))) !== change.sha256
          || await git(cwd, 'diff', '--name-only', snapshot.commit, change.commit) !== profilePath) {
        throw new Error('Unreviewed checkout changes');
      }
      try {
        const report = await verifyMaven(cwd);
        return { evidence: await artifact(context, 'verification.json', report), detail: report };
      } catch (error) {
        await git(cwd, 'revert', '--no-edit', change.commit);
        const restored = await git(cwd, 'rev-parse', 'HEAD^{tree}') === snapshot.tree
          && !await git(cwd, 'status', '--porcelain', '--untracked-files=all');
        throw Object.assign(new Error('Validation failed'), {
          code: 'SECURITY_VALIDATION_FAILED', detail: { ...error.detail, restored },
        });
      }
    }],
    ['security-review', async context => {
      const report = await evidence(context, 'validation.maven', 'verification.json');
      return live(context, 'validator', 'review.json',
        { expected: scope, checks: testChecks, evidence: report },
        { disposition: enumOf(['pass', 'concern']), supportingChecks: list(enumOf(testChecks)), limitation: str },
        value => value.disposition === 'pass' && new Set(value.supportingChecks).size === testChecks.length);
    }],
  ];
}

function requireDesignApproval(context) {
  if (JSON.stringify(context.plan) !== JSON.stringify(securityPlan(true, hasReleaseNotes(context.plan)))
      || context.states['design.approval']?.state !== 'approved') {
    throw Object.assign(new Error('The revised design requires human approval'), { code: 'DESIGN_NOT_APPROVED' });
  }
}

function approvedConfig(value) {
  return value.endpoint === scope.endpoint && value.attempts === scope.attempts
    && value.windowSeconds === scope.windowSeconds;
}

export async function snapshotFiles(root, cwd, files, branch, message) {
  await mkdir(dirname(cwd), { recursive: true, mode: 0o700 });
  if (await realpath(dirname(cwd)) !== dirname(cwd)) throw new Error('Invalid run directory');
  await mkdir(cwd, { mode: 0o700 });
  for (const file of files) await copyProjectFile(root, cwd, file);
  await git(cwd, 'init', '-q', '-b', branch);
  await git(cwd, 'add', '--', ...files);
  await git(cwd, 'commit', '-qm', message);
  return { commit: await git(cwd, 'rev-parse', 'HEAD'), tree: await git(cwd, 'rev-parse', 'HEAD^{tree}') };
}

export async function copyProjectFile(root, cwd, file) {
  const source = join(root, file);
  if (await realpath(source) !== source || !(await lstat(source)).isFile()) {
    throw new Error('Expected regular source files');
  }
  const destination = join(cwd, file);
  await mkdir(dirname(destination), { recursive: true });
  if (await realpath(dirname(destination)) !== dirname(destination)) throw new Error('Invalid destination path');
  await copyFile(source, destination);
}

export async function git(cwd, ...args) {
  const result = await runProcess('git', [
    '-c', 'init.templateDir=', '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgsign=false',
    '-c', 'user.name=Local Demo Coordinator', '-c', 'user.email=coordinator@example.invalid', ...args,
  ], { cwd, env: hostEnv({ GIT_CONFIG_GLOBAL: '/dev/null', GIT_CONFIG_NOSYSTEM: '1' }) });
  if (result.exit !== 0) throw Object.assign(new Error('Git command failed'), {
    code: 'GIT_EXIT', detail: { operation: args[0], exit: result.exit },
  });
  return result.stdout.trim();
}

export function mavenTestEnv() {
  const url = process.env.TEST_DATABASE_URL ?? '';
  const username = process.env.TEST_DATABASE_USERNAME ?? '';
  if (!/^jdbc:postgresql:\/\/(?:127\.0\.0\.1|localhost):[0-9]+\/[a-zA-Z0-9_]+$/.test(url) || !username) {
    throw Object.assign(new Error('Missing local test database'), { detail: { reason: 'TEST_DATABASE_REQUIRED' } });
  }
  return hostEnv({
    TEST_DATABASE_URL: url, TEST_DATABASE_USERNAME: username,
    TEST_DATABASE_PASSWORD: process.env.TEST_DATABASE_PASSWORD ?? '',
  });
}

export async function verifyMaven(cwd, testCases = ['securityDemoLimitsCreationOnlyAndLeavesBaselineUnlimited']) {
  const args = ['-B', '-ntp', '-o', 'verify'];
  if (process.env.MAVEN_REPO_LOCAL) args.unshift('-Dmaven.repo.local=' + process.env.MAVEN_REPO_LOCAL);
  const result = await runProcess('mvn', args, {
    cwd, timeout: 90_000, env: mavenTestEnv(),
  });
  if (result.exit !== 0) throw Object.assign(new Error('Maven verification failed'), {
    detail: { command: 'mvn -B -ntp -o verify', exit: result.exit },
  });
  const units = await Promise.all(unitSuites.map(suite => counts(cwd, 'target/surefire-reports', 'service.' + suite)));
  const integration = await counts(cwd, 'target/failsafe-reports', 'UrlApiIT');
  const reportedMethods = new Set([...integration.xml.matchAll(/<testcase\b[^>]*\bname="([^"]+)"/g)]
    .map(match => match[1].split('(')[0]));
  const missing = testCases.filter(testCase => !reportedMethods.has(testCase));
  if (missing.length) {
    throw Object.assign(new Error('Missing scenario integration test evidence'), {
      detail: { command: 'mvn -B -ntp -o verify', exit: result.exit, missing },
    });
  }
  return {
    command: 'mvn -B -ntp -o verify', exit: result.exit,
    unitTests: units.reduce((total, suite) => total + suite.total, 0), integrationTests: integration.total,
    testCases,
    reports: [...units.map(suite => suite.sha256), integration.sha256],
    accepted: testChecks, target: 'disposable local PostgreSQL',
  };
}

async function counts(cwd, directory, suite) {
  const xml = await readFile(join(cwd, directory, 'TEST-com.example.urlshortener.' + suite + '.xml'), 'utf8');
  const header = xml.match(/<testsuite\b[^>]*>/)?.[0] ?? '';
  const total = Number(header.match(/\btests="(\d+)"/)?.[1] ?? 0);
  if (total < 1 || !['failures', 'errors', 'skipped'].every(key => header.includes(key + '="0"'))) {
    throw new Error('Missing passing Maven test report');
  }
  return { xml, total, sha256: digest(xml) };
}
