import { spawn } from 'node:child_process';

export function hostEnv(extra = {}) {
  const keys = ['PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'TMPDIR', 'JAVA_HOME', 'CODEX_HOME'];
  return { ...Object.fromEntries(keys.filter(key => process.env[key]).map(key => [key, process.env[key]])), ...extra };
}

export function runProcess(command, args, { cwd, env = hostEnv(), input = '', timeout = 30_000,
  captureStderr = false } = {}) {
  return new Promise((resolve, reject) => {
    const detached = process.platform !== 'win32';
    const child = spawn(command, args, {
      cwd, env, detached, shell: false, stdio: ['pipe', 'pipe', 'pipe'],
    });
    const output = [];
    const errors = [];
    let bytes = 0;
    let errorBytes = 0;
    let failure;
    function stop(code) {
      if (failure) return;
      failure = code;
      try {
        if (child.pid) process.kill(detached ? -child.pid : child.pid, 'SIGKILL');
      } catch (error) {
        if (error.code !== 'ESRCH') reject(error);
      }
    }
    const timer = setTimeout(() => stop('TIMEOUT'), timeout);
    child.stdout.on('data', chunk => {
      bytes += chunk.length;
      if (bytes > 1024 * 1024) stop('OUTPUT_LIMIT');
      else output.push(chunk);
    });
    child.stderr.on('data', chunk => {
      if (captureStderr && errorBytes < 32 * 1024) errors.push(chunk.subarray(0, 32 * 1024 - errorBytes));
      errorBytes += chunk.length;
    });
    child.stdin.on('error', () => {});
    child.stdin.end(input);
    child.on('error', error => {
      clearTimeout(timer);
      reject(error);
    });
    child.on('close', (exit, signal) => {
      clearTimeout(timer);
      if (failure) {
        reject(Object.assign(new Error(failure), { code: failure, detail: { command, exit, signal } }));
      } else {
        resolve({ exit, stdout: Buffer.concat(output).toString('utf8'),
          ...(captureStderr ? { stderr: Buffer.concat(errors).toString('utf8') } : {}) });
      }
    });
  });
}
