import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

import { runProcess } from './process.mjs';
import { mavenTestEnv } from './security.mjs';
import { digest } from './workflow.mjs';

const integrationCases = [
  'createsAndRedirectsUsingTheConfiguredOriginAndOriginalDestination',
  'countsAllOneHundredConcurrentRedirects',
  'preservesLinksAndCountsAcrossApplicationRestart',
  'rejectsBadBodiesAndNeverFetchesDestination',
  'returns503AndDoesNotRedirectWhenTheCounterCannotCommit',
];
const unitSuites = ['ShortCodeGeneratorTest', 'UrlServiceTest', 'UrlValidatorTest'];

export async function runGreenfieldMaven(cwd, projectRoot) {
  if (process.platform !== 'darwin') throw new Error('Install a verified test sandbox before running generated code');
  const base = mavenTestEnv();
  const java = await realpath(base.JAVA_HOME);
  const cache = await realpath(process.env.MAVEN_REPO_LOCAL ?? join(base.HOME, '.m2', 'repository'));
  const location = await runProcess('/usr/bin/which', ['mvn'], { cwd });
  if (location.exit !== 0) throw new Error('Maven not found');
  const maven = await realpath(location.stdout.trim());
  const tmp = join(cwd, '.orchestrator', 'sandbox-tmp');
  await mkdir(tmp, { recursive: true, mode: 0o700 });
  const settings = join(tmp, 'settings.xml');
  await writeFile(settings, '<settings/>\n');
  const opts = systemProfile(cwd, java, cache, dirname(dirname(maven)));
  const sandboxed = (command, args, timeout) => runProcess('/usr/bin/sandbox-exec', ['-p', opts, command, ...args], {
    cwd, timeout, captureStderr: true,
    env: { ...base, TMPDIR: tmp, MAVEN_SKIP_RC: '1', JAVA_TOOL_OPTIONS: '-Djava.io.tmpdir=' + tmp },
  });
  const outside = await mkdtemp(join(tmpdir(), 'greenfield-boundary-'));
  try {
    const readProbe = await sandboxed('/bin/cat', [join(projectRoot, 'AGENTS.md')]);
    const allowedProbe = await sandboxed('/bin/cat', [join(cwd, 'pom.xml')]);
    const writeProbe = await sandboxed('/usr/bin/touch', [join(outside, 'canary')]);
    const networkProbe = await sandboxed('/usr/bin/nc', ['-G', '1', '-vz', '192.0.2.1', '443']);
    const denied = result => result.exit !== 0 && /Operation not permitted|Permission denied/.test(result.stderr);
    if (!denied(readProbe) || allowedProbe.exit !== 0 || !denied(writeProbe) || !denied(networkProbe)) {
      throw Object.assign(new Error('Generated-code sandbox preflight failed'), { code: 'SANDBOX_PREFLIGHT',
        detail: { read: readProbe.exit, allowed: allowedProbe.exit, write: writeProbe.exit, network: networkProbe.exit,
          diagnostic: allowedProbe.stderr.trim().slice(0, 400) } });
    }
  } finally {
    await rm(outside, { recursive: true, force: true });
  }
  const args = [
    '-B', '-ntp', '-o', '-s', settings, '-Daether.syncContext.named.factory=noop', '-Dmaven.repo.local=' + cache,
    '-DargLine=-javaagent:' + join(cache, 'org/mockito/mockito-core/5.17.0/mockito-core-5.17.0.jar'),
    '-Dit.test=UrlApiIT#' + integrationCases.join('+'), 'clean', 'verify',
  ];
  const command = ['mvn', ...args];
  const result = await sandboxed(maven, args, 120_000);
  if (result.exit !== 0) {
    const errors = result.stdout.split('\n').filter(line => /\[ERROR\]|Failures: [1-9]|Errors: [1-9]/.test(line));
    const stderr = result.stderr.split('\n').filter(line => /Operation not permitted|Permission denied|^sandbox-exec:/.test(line));
    throw Object.assign(new Error('Greenfield Maven verification failed'), {
      code: 'GREENFIELD_MAVEN_FAILED',
      detail: { command, exit: result.exit, errors: [...errors.slice(0, 16), ...stderr.slice(-3)] },
    });
  }
  const units = await Promise.all(unitSuites.map(name => report(cwd, 'surefire', 'service.' + name)));
  const api = await report(cwd, 'failsafe', 'UrlApiIT');
  if (api.methods.size !== integrationCases.length || integrationCases.some(name => !api.methods.has(name))) {
    throw new Error('Missing greenfield HTTP acceptance evidence');
  }
  return { command, exit: result.exit,
    sandbox: 'macOS filesystem sandbox with loopback networking', unitTests: units.reduce((sum, item) => sum + item.total, 0),
    integrationTests: api.total, accepted: integrationCases, reports: [...units.map(item => item.sha256), api.sha256] };
}

function systemProfile(cwd, java, cache, maven) {
  const paths = [cwd, java, cache, maven];
  return `(version 1)
    (allow default)
    (deny file-read-data (subpath "/Users") (subpath "/private/tmp") (subpath "/private/var/folders")
      (subpath "/Volumes") (subpath "/private/etc/ssh"))
    (allow file-read-data ${paths.map(path => '(subpath ' + JSON.stringify(path) + ')').join(' ')})
    (deny file-write*)
    (allow file-write* (subpath ${JSON.stringify(cwd)}) (literal "/dev/null"))
    (deny network*)
    (allow network-bind (local ip "localhost:*"))
    (allow network-inbound (local ip "localhost:*"))
    (allow network-outbound (remote ip "localhost:*"))`;
}

async function report(cwd, phase, name) {
  const xml = await readFile(join(cwd, 'target', phase + '-reports', 'TEST-com.example.urlshortener.' + name + '.xml'), 'utf8');
  const header = xml.match(/<testsuite\b[^>]*>/)?.[0] ?? '';
  const total = Number(header.match(/\btests="(\d+)"/)?.[1] ?? 0);
  if (!total || !['failures', 'errors', 'skipped'].every(key => header.includes(key + '="0"'))) {
    throw new Error('Missing passing test report');
  }
  const methods = new Set([...xml.matchAll(/<testcase\b[^>]*\bname="([^"]+)"/g)].map(match => match[1].split('(')[0]));
  return { total, methods, sha256: digest(xml) };
}
