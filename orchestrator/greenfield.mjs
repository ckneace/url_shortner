import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';

import { codexTask } from './codex.mjs';
import { runProcess } from './process.mjs';
import { git, runArtifacts } from './security.mjs';
import { digest, hasReleaseNotes, releaseTasks } from './workflow.mjs';

const reference = '8fa28e3b68a9585a1a5b1dafe154dba88eb17c64';
const java = 'src/main/java/com/example/urlshortener/';
const tests = 'src/test/java/com/example/urlshortener/';
const migration = 'src/main/resources/db/migration/V1__create_url_mappings.sql';
const fixtureFiles = ['.gitignore', 'pom.xml', 'src/main/resources/application.properties', migration,
  tests + 'UrlApiIT.java', ...['UrlServiceTest', 'UrlValidatorTest', 'ShortCodeGeneratorTest']
    .map(name => tests + 'service/' + name + '.java')];
const files = {
  application: 'Application',
  controller: 'controller/UrlController',
  errors: 'controller/ApiExceptionHandler',
  problem: 'controller/ApiProblem',
  errorResponse: 'model/ApiErrorResponse',
  created: 'model/CreatedUrl',
  analytics: 'model/UrlAnalytics',
  repository: 'repository/UrlRepository',
  jdbc: 'repository/JdbcUrlRepository',
  service: 'service/UrlService',
  validator: 'service/UrlValidator',
  generator: 'service/ShortCodeGenerator',
  failure: 'service/UrlServiceException',
};
const routes = [
  'POST /api/urls with exactly the url field returns 201 and keys shortCode, shortUrl, originalUrl.',
  'GET /{code} returns 302 with Location and Cache-Control no-store after the atomic count update. HEAD returns 405.',
  'GET /api/urls/{code}/analytics returns 200 and keys shortCode, clickCount. Unknown or malformed codes return 404.',
];
const contract = {
  routes,
  storage: 'Use Spring JdbcClient, prepared statements, V1 url_mappings and PostgreSQL. INSERT ON CONFLICT (short_code) DO NOTHING. Increment and retrieve original_url in a single UPDATE RETURNING.',
  validation: 'Do not fetch, resolve or connect to a destination. Use literal unencoded paths, only HTTP(S) destinations without credentials, max 2048 ASCII bytes after URI normalization, 16 KiB request body limit. Reject duplicate JSON keys and trailing tokens. Generate cryptographically random ten-character Base62 codes and retry a collision five times total.',
  errors: 'Every JSON error has error.code, error.message and error.requestId matching the X-Request-Id response header. Use INVALID_JSON for bad JSON, INVALID_REQUEST for wrong object shape, INVALID_URL for a missing, non-string or invalid url, UNSUPPORTED_MEDIA_TYPE for 415, PAYLOAD_TOO_LARGE for 413, STORAGE_UNAVAILABLE for a 503 on persistence failure, CODE_SPACE_RETRY_EXHAUSTED for exhausted collisions, SHORT_URL_NOT_FOUND for 404, and INTERNAL_ERROR for 500. Put request IDs on responses without logging sensitive data.',
  layout: 'Use controller, service, repository (port and implementation together), model, and root Spring Boot Application. The Spring service class wires the configured shortener.public-base-url via Application or its bean constructor. No authentication, expiration or throttling.',
};
const str = { type: 'string' };
const verdict = { type: 'string', enum: ['pass', 'concern'] };
const check = (id, ...dependsOn) => ({ id, kind: 'check', check: 'greenfield-' + id, dependsOn });
const gate = (id, ...dependsOn) => ({ id, kind: 'approval', dependsOn });
const generatedFile = context => context.states.generate.attempts === 1
  ? 'generated-sources.json' : 'revised-sources.json';
const reviewFile = context => context.states['source-review'].attempts === 1
  ? 'source-review.json' : 'revised-source-review.json';

export function greenfieldPlan(withNotes = false) {
  return { schemaVersion: 1, scenario: 'basic-url-shortener', contract, tasks: [
    check('scaffold'),
    check('design', 'scaffold'),
    check('test-plan', 'scaffold'),
    gate('design.approval', 'design', 'test-plan'),
    check('generate', 'design.approval'),
    check('source-review', 'generate'),
    check('maven', 'source-review'),
    check('review', 'maven'),
    ...releaseTasks('review', withNotes),
  ] };
}

export function greenfieldChecks(root, stateDir, agent = codexTask) {
  const { artifact, evidence } = runArtifacts(stateDir);
  const checkout = context => join(stateDir, context.id, 'checkout');
  async function live(context, role, file, input, schema, options) {
    const result = await agent(root, role, input, schema, options);
    const stored = await artifact(context, file, result.value);
    if (result.value.disposition === 'concern') {
      throw Object.assign(new Error('Codex review raised a concern'), {
        code: 'REVIEW_CONCERN', detail: { ...result.detail, evidence: stored },
      });
    }
    return { evidence: stored, detail: result.detail };
  }
  return [
    ['greenfield-scaffold', async context => {
      const cwd = checkout(context);
      await mkdir(dirname(cwd), { recursive: true, mode: 0o700 });
      if (await realpath(dirname(cwd)) !== dirname(cwd)) throw new Error('Invalid run directory');
      await mkdir(cwd, { mode: 0o700 });
      for (const path of fixtureFiles) {
        const result = await runProcess('git', ['show', reference + ':' + path], { cwd: root });
        if (result.exit !== 0 || !result.stdout) throw new Error('Missing pinned scaffold file');
        const dest = join(cwd, path);
        await mkdir(dirname(dest), { recursive: true });
        await writeFile(dest, result.stdout, { flag: 'wx' });
      }
      await git(cwd, 'init', '-q', '-b', 'greenfield-demo');
      await git(cwd, 'add', '--', ...fixtureFiles);
      await git(cwd, 'commit', '-qm', 'Maven, V1 schema and acceptance tests only');
      const snapshot = { commit: await git(cwd, 'rev-parse', 'HEAD'), sourceFiles: 0 };
      return { evidence: await artifact(context, 'baseline.json', snapshot), detail: snapshot };
    }],
    ['greenfield-design', context => live(context, 'planner', 'design.json',
      { scenario: 'clean URL shortener', contract, files, schema: 'approved V1 supplied in scaffold',
        objective: 'Design the three supplied endpoints. In design, name each package (controller, service, repository, model) and describe its responsibilities and dependencies.',
        format: 'Return exactly five short steps in dependency order, including independent checks within those five entries. Keep each other field under 1,500 characters.' },
      { design: str, steps: { type: 'array', items: str }, risks: str, invariants: str }, { maxStringLength: 5000 })],
    ['greenfield-test-plan', context => live(context, 'validator', 'test-plan.json',
      { scenario: 'plan the greenfield acceptance checks before any product code exists', contract,
        format: 'Use no more than four short sentences in each field.',
        checks: ['create', 'redirect', 'analytics', 'restart', 'concurrent counts', 'bad input', 'database failure'] },
      { testPlan: str, failureCases: str }, { maxStringLength: 5000 })],
    ['greenfield-generate', async context => {
      requireApproval(context);
      if (context.attempt > 1) {
        const original = await evidence(context, 'generate', 'generated-sources.json');
        const notes = JSON.parse(await readFile(join(stateDir, context.id, 'compile-diagnostic.json'), 'utf8'));
        const repairedFiles = Object.keys(files).filter(name =>
          notes.errors?.some(line => line.includes(java + files[name] + '.java'))
          || (files[name].startsWith('service/') && hasFrameworkImports(original[name])));
        if (repairedFiles.some(name => files[name].startsWith('service/')) && !repairedFiles.includes('application')) {
          repairedFiles.push('application');
        }
        if (!repairedFiles.length || repairedFiles.length > 5) {
          throw new Error('Expected a bounded Java compile repair');
        }
        const result = await agent(root, 'developer', {
          scenario: 'greenfield repair', contract, errors: notes.errors?.map(line => line.replaceAll(root, '<workspace>')),
          instructions: 'Fix only the supplied compile failures and affected class boundaries. Keep services framework-free and wire their dependencies in Application. Preserve public method signatures and request ID fields. PostgreSQL already bounds lock waits, and JdbcClient autocommit commits the update before redirect.',
          sources: Object.fromEntries(repairedFiles.map(name => [name, original[name]])),
        }, Object.fromEntries(repairedFiles.map(name => [name, str])), { maxStringLength: 6000 });
        await artifact(context, 'repair-lineage.json',
          { originalSha256: context.states.generate.evidence[0].sha256, repairedFiles });
        return { evidence: await artifact(context, generatedFile(context), { ...original, ...result.value }),
          detail: result.detail };
      }
      const design = await evidence(context, 'design', 'design.json');
      const testPlan = await evidence(context, 'test-plan', 'test-plan.json');
      const sources = await Promise.all(fixtureFiles.filter(name => name.startsWith(tests) || name === migration)
        .map(async name => [name, await readFile(join(checkout(context), name), 'utf8')]));
      return live(context, 'developer', 'generated-sources.json',
        { scenario: 'greenfield', contract, design, testPlan, targetPackage: 'com.example.urlshortener',
          outputFiles: files, instructions: 'Implement only the approved greenfield contract. Use plan notes as context, retaining only their relevant greenfield details.',
          apiTests: 'The real HTTP tests exercise the stated API, restart, concurrent click increments and database failure.',
          fixtureContracts: Object.fromEntries(sources) }, Object.fromEntries(Object.keys(files).map(key => [key, str])),
        { maxStringLength: 12000 });
    }],
    ['greenfield-source-review', async context => {
      const code = await evidence(context, 'generate', generatedFile(context));
      for (const [key, file] of Object.entries(files)) verifySource(code[key], file);
      return live(context, 'validator', reviewFile(context), { contract, code,
        scope: 'Review only. Flag external HTTP/DNS, shell execution, filesystem operations, data leaks or arbitrary SQL. The coordinator runs trusted tests.' },
      { disposition: verdict, findings: str, limitation: str });
    }],
    ['greenfield-maven', async context => {
      requireApproval(context);
      await evidence(context, 'source-review', reviewFile(context));
      const snapshot = await evidence(context, 'scaffold', 'baseline.json');
      const code = await evidence(context, 'generate', generatedFile(context));
      const cwd = checkout(context);
      if (await realpath(cwd) !== cwd || await git(cwd, 'rev-parse', 'HEAD') !== snapshot.commit) {
        throw new Error('Expected the original scaffold commit');
      }
      const status = await git(cwd, 'status', '--porcelain', '--untracked-files=all');
      const expected = Object.values(files).map(file => '?? ' + java + file + '.java');
      const original = context.attempt === 1 ? null
        : JSON.parse(await readFile(join(stateDir, context.id, 'generated-sources.json'), 'utf8'));
      if ((!original && status) || (original && status.split('\n').sort().join('\n') !== expected.sort().join('\n'))) {
        throw new Error('Unexpected files in the run checkout');
      }
      if (original) {
        for (const [key, file] of Object.entries(files)) {
          const dest = join(cwd, java + file + '.java');
          if (await realpath(dest) !== dest || await readFile(dest, 'utf8') !== original[key].trim() + '\n') {
            throw new Error('Only the prior generated candidate may be repaired');
          }
        }
      }
      const { runGreenfieldMaven } = await import('./greenfield-validation.mjs');
      for (const [key, file] of Object.entries(files)) {
        verifySource(code[key], file);
        const dest = join(cwd, java + file + '.java');
        await mkdir(dirname(dest), { recursive: true });
        await writeFile(dest, code[key].trim() + '\n', { flag: original ? 'w' : 'wx' });
      }
      let report;
      try {
        report = await runGreenfieldMaven(cwd, root);
      } catch (error) {
        if (context.attempt === 1 && error.detail?.errors?.some(line => line.includes('COMPILATION ERROR'))) {
          await artifact(context, 'compile-diagnostic.json', { errors: error.detail.errors });
        }
        throw error;
      }
      await git(cwd, 'add', '--', ...Object.values(files).map(file => java + file + '.java'));
      await git(cwd, 'commit', '-qm', 'Build basic shortener with live Codex');
      const detail = { ...report, commit: await git(cwd, 'rev-parse', 'HEAD') };
      return { evidence: await artifact(context, 'verification.json', detail), detail };
    }],
    ['greenfield-review', async context => live(context, 'validator', 'review.json',
      { contract, evidence: await evidence(context, 'maven', 'verification.json') },
      { disposition: verdict, supportingChecks: str, limitation: str })],
  ];
}

function requireApproval(context) {
  if (JSON.stringify(context.plan) !== JSON.stringify(greenfieldPlan(hasReleaseNotes(context.plan)))
      || context.states['design.approval']?.state !== 'approved') {
    throw Object.assign(new Error('Greenfield design requires human approval'), { code: 'DESIGN_NOT_APPROVED' });
  }
}

function verifySource(source, file) {
  const parts = file.split('/');
  const className = parts.pop();
  const packageName = ['com.example.urlshortener', ...parts].join('.');
  if (typeof source !== 'string' || !source.trim().startsWith('package ' + packageName + ';')
      || !new RegExp('\\b(?:class|interface|record)\\s+' + className + '\\b').test(source)
      || /\b(?:ProcessBuilder|Runtime\.getRuntime|java\.io\.(?:File|FileOutputStream)|java\.nio\.file|java\.net\.(?:http|Socket|InetAddress)|ClassLoader|java\.lang\.reflect|System\.getenv)\b/.test(source)
      || (file.startsWith('service/') && hasFrameworkImports(source))) {
    throw Object.assign(new Error('Generated source violates the scoped Java contract'), {
      code: 'SOURCE_SCOPE', detail: { file },
    });
  }
}

function hasFrameworkImports(source) {
  return /import (?:org\.springframework|jakarta)\./.test(source);
}
