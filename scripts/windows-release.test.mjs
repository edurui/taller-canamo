// Offline only. Each test owns a temporary repository and generates its own Ed25519 key.
import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, randomBytes, sign } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import {
  checkVersion,
  finish,
  publish,
  stage,
  verifySignature,
  wantsBuild,
} from './windows-release.mjs';

const version = '1.2.9';
const file = 'Taller-Canamo-' + version + '-Windows-x64.exe';
const data = Buffer.from('Synthetic installer bytes only');
const releases = 'https://github.com/edurui/taller-canamo/releases';
const digest = (bytes) => createHash('sha256').update(bytes).digest('hex');
const encode = (input) => Buffer.from(input).toString('base64');

function signed() {
  const { publicKey, privateKey } = generateKeyPairSync('ed25519');
  const id = randomBytes(8);
  const raw = publicKey.export({ type: 'spki', format: 'der' }).subarray(-32);
  const key = encode(
    'untrusted comment: test\n' + encode(Buffer.concat([Buffer.from('Ed'), id, raw])),
  );
  const signature = sign(null, createHash('blake2b512').update(data).digest(), privateKey);
  const comment = 'timestamp:1\tfile:' + file + '\tversion:' + version;
  const global = sign(null, Buffer.concat([signature, Buffer.from(comment)]), privateKey);
  const lines = [
    'untrusted comment: synthetic test',
    encode(Buffer.concat([Buffer.from('ED'), id, signature])),
    'trusted comment: ' + comment,
    encode(global),
  ];
  return { key, signature: encode(lines.join('\n') + '\n'), lines };
}

test('ED verifies the binary and the signed file and version, and rejects substitutions', () => {
  const { key, signature, lines } = signed();
  verifySignature(data, signature, key, version, file);
  verifySignature(data, encode(lines.join('\r\n')), key, version, file);
  assert.throws(
    () => verifySignature(Buffer.from('tampered'), signature, key, version, file),
    /instalador/,
  );
  assert.throws(() => verifySignature(data, signature, signed().key, version, file));
  assert.throws(() => verifySignature(data, signature, key, '1.2.10', file), /otra versión/);
  assert.throws(() => verifySignature(data, signature, key, version, 'other.exe'), /otra versión/);
  for (const index of [1, 2, 3]) {
    const changed = [...lines];
    if (index === 2) changed[index] = changed[index].replace('timestamp:1', 'timestamp:2');
    else {
      const bytes = Buffer.from(changed[index], 'base64');
      bytes[bytes.length - 1] ^= 1;
      changed[index] = encode(bytes);
    }
    assert.throws(() => verifySignature(data, encode(changed.join('\n')), key, version, file));
  }
});

test('release tags are ordered numerically and never permit downgrades or duplicate builds', () => {
  assert.equal(wantsBuild(version, []), true);
  assert.equal(wantsBuild('1.2.10', ['v1.2.9', 'v1.10.0-beta', 'other', '']), true);
  assert.equal(wantsBuild(version, ['v' + version]), false);
  for (const higher of ['v1.2.10', 'v1.10.0', 'v2.0.0'])
    assert.throws(() => wantsBuild(version, ['v' + version, higher]), /posterior/);
  for (const invalid of ['01.2.3', 'v1.2.3', '1.2', '1.2.3-rc', '1.2.3+build'])
    assert.throws(() => wantsBuild(invalid, []));
});

function write(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(
    path,
    typeof value === 'string' || Buffer.isBuffer(value) ? value : JSON.stringify(value, null, 2),
  );
}
const read = (path) => JSON.parse(readFileSync(path, 'utf8'));

function repository(t, pubkey = 'test') {
  const cwd = process.cwd();
  const temp = mkdtempSync(join(tmpdir(), 'canamo-release-test-'));
  t.after(() => {
    process.chdir(cwd);
    rmSync(temp, { recursive: true, force: true });
  });
  process.chdir(temp);
  const pkg = { name: 'taller-canamo', version };
  write('package.json', pkg);
  write('package-lock.json', { ...pkg, packages: { '': pkg, 'node_modules/demo': { version } } });
  write('src-tauri/tauri.conf.json', {
    version,
    plugins: {
      updater: {
        pubkey,
        requireSignedVersion: true,
        endpoints: [releases + '/latest/download/latest.json'],
      },
    },
  });
  write('src-tauri/Cargo.toml', '[package]\nversion = "' + version + '"\n');
  write(
    'src-tauri/Cargo.lock',
    '[[package]]\nname = "taller-canamo"\nversion = "' + version + '"\n',
  );
  write('pyproject.toml', '[project]\nversion = "' + version + '"\n');
  write('backend/taller/__init__.py', '__version__ = "' + version + '"\n');
  write('backend/taller/release-policy.json', { application_version: version });
}

test('checkVersion updates all local version fields without changing dependency versions', (t) => {
  repository(t);
  assert.equal(checkVersion(), version);
  assert.equal(checkVersion(true), '1.2.10');
  assert.equal(checkVersion(), '1.2.10');
  assert.equal(read('package-lock.json').packages['node_modules/demo'].version, version);
});

test('incoherent files or an untrusted updater prevent any version bump', (t) => {
  repository(t);
  const policy = 'backend/taller/release-policy.json';
  write(policy, { application_version: '1.2.0' });
  assert.throws(() => checkVersion(true), /incoherente/);
  write(policy, { application_version: version });
  const path = 'src-tauri/tauri.conf.json';
  const config = read(path);
  config.plugins.updater.requireSignedVersion = false;
  write(path, config);
  assert.throws(() => checkVersion(true));
  config.plugins.updater.requireSignedVersion = true;
  config.plugins.updater.endpoints = ['https://example.invalid/latest.json'];
  write(path, config);
  assert.throws(() => checkVersion(true));
  assert.equal(read('package.json').version, version);
});

function candidate() {
  const name = 'Talleres El Canamo - Desarrollo_' + version + '_x64-setup.exe';
  const exe = 'candidate/src-tauri/target/release/bundle/nsis/' + name;
  write(exe, data);
  const artifacts = [{ path: 'bundle\\nsis\\' + name, sha256: digest(data) }];
  const files = [
    'package.json',
    'src-tauri/tauri.conf.json',
    'src-tauri/Cargo.lock',
    'backend/taller/release-policy.json',
  ];
  write('candidate/reports/windows-artifacts.json', {
    target: 'x86_64-pc-windows-msvc',
    embedded_release_policy: { edition: 'release_candidate' },
    artifacts,
    source_hashes: Object.fromEntries(files.map((path) => [path, digest(readFileSync(path))])),
  });
  write('candidate/reports/windows-installed-sidecar.json', {
    ok: true,
    details: { version },
    artifacts,
  });
  write('candidate/reports/desktop/result.json', { ok: true, checks: Array(5).fill('synthetic') });
  write('candidate/reports/quality/result.json', { ok: true });
  write('candidate/reports/desktop/webview-debug-policy.json', { restored: true });
  return exe;
}

test('stage and finish preserve bytes and bind the update feed to the signed installer', (t) => {
  const { key, signature } = signed();
  repository(t, key);
  candidate();
  stage('candidate', 'output', version);
  assert.deepEqual(readFileSync(join('output', file)), data);
  write(join('output', file + '.sig'), signature);
  finish('output', version);
  const result = read('output/latest.json');
  assert.equal(result.version, version);
  assert.deepEqual(result.platforms, {
    'windows-x86_64': { url: releases + '/download/v' + version + '/' + file, signature },
  });
  assert.equal(readFileSync('output/SHA256SUMS.txt', 'utf8'), digest(data) + '  ' + file + '\n');
});

test('stage rejects modified binaries, source drift, duplicate installers or failed checks', (t) => {
  repository(t);
  const reject = () => {
    assert.throws(() => stage('candidate', 'output', version));
    assert(!existsSync('output'));
  };
  write(candidate(), 'modified');
  reject();
  candidate();
  write('candidate/reports/quality/result.json', { ok: false });
  reject();
  candidate();
  const path = 'candidate/reports/windows-artifacts.json';
  const manifest = read(path);
  manifest.artifacts.push(manifest.artifacts[0]);
  write(path, manifest);
  reject();
  candidate();
  write('package.json', { version: '1.2.10' });
  reject();
});

test('draft publication checks all digests, resumes an interruption and never replaces an EXE', (t) => {
  const { key, signature } = signed();
  repository(t, key);
  write(join('output', file), data);
  write(join('output', file + '.sig'), signature);
  finish('output', version);
  const commit = 'a'.repeat(40);
  const environment = {
    GITHUB_SHA: commit,
    GITHUB_REPOSITORY: 'edurui/taller-canamo',
    GITHUB_REF: 'refs/heads/main',
    GITHUB_EVENT_NAME: 'push',
  };
  for (const [name, value] of Object.entries(environment)) {
    const old = process.env[name];
    t.after(() => {
      if (old === undefined) delete process.env[name];
      else process.env[name] = old;
    });
    process.env[name] = value;
  }
  let record,
    fail = true,
    head = commit,
    installerUploads = 0;
  const invoke = (...args) => {
    const [cmd, sub, tag, path] = args;
    if (cmd === 'api') {
      if (sub.endsWith('/commits/main')) return head;
      if (args.includes('--paginate')) return record?.assets.length ? '42' : '';
      if (sub.endsWith('/releases') && path === 'POST') {
        assert(args.includes('draft=true') && args.includes('tag_name=v' + version));
        assert(args.includes('target_commitish=' + commit) && args.includes('.id'));
        record = { draft: true, tag_name: 'v' + version, target_commitish: commit, assets: [] };
        return '42';
      }
      if (sub === '-X' && tag === 'DELETE') {
        assert(path.endsWith('/assets/2'));
        record.assets = record.assets.filter((asset) => asset.id !== 2);
        return '';
      }
      assert(sub.endsWith('/releases/42'));
      return JSON.stringify(record);
    }
    assert.equal(cmd, 'release');
    assert.equal(tag, 'v' + version);
    if (sub === 'upload') {
      const name = path.split(/[\\/]/).at(-1);
      if (name === file) installerUploads++;
      if (name === 'latest.json' && fail) throw Error('interrupted');
      record.assets.push({
        name,
        id: record.assets.length + 1,
        digest: 'sha256:' + digest(readFileSync(path)),
      });
    } else {
      assert.equal(sub, 'edit');
      assert.equal(record.assets.length, 4);
      assert(args.includes('--draft=false') && args.includes('--latest'));
      record.draft = false;
    }
  };
  const submit = () => publish('output', version, invoke);
  process.env.GITHUB_REF = 'refs/heads/pre';
  assert.throws(submit);
  process.env.GITHUB_REF = 'refs/heads/main';
  assert.throws(submit, /interrupted/);
  assert.equal(record.assets.length, 2);
  assert(record.draft);
  head = 'b'.repeat(40);
  assert.throws(submit, /avanzado/);
  head = commit;
  const exe = record.assets[0];
  const saved = exe.digest;
  exe.digest = 'invalid';
  assert.throws(submit, /instalador diferente/);
  exe.digest = saved;
  record.assets[1].digest = 'incomplete';
  fail = false;
  submit();
  assert.equal(installerUploads, 1);
  assert.equal(record.draft, false);
  assert.throws(submit, /publicada/);
});
