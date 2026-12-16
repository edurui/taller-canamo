// Run from the repository root. No signing key is needed for versioning or verification.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash, createPublicKey, verify } from 'node:crypto';
import { readFileSync, writeFileSync, mkdirSync, copyFileSync, readdirSync } from 'node:fs';
import { basename, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const read = (file) => readFileSync(file, 'utf8');
const json = (file) => JSON.parse(read(file).replace(/^\uFEFF/, ''));
const slug = 'edurui/taller-canamo';
const base = 'https://github.com/' + slug + '/releases';
const semver = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
const sha = (file) => createHash('sha256').update(readFileSync(file)).digest('hex');
const cli = (...args) => execFileSync('gh', args, { encoding: 'utf8' }).trim();
const version = () => json('package.json').version;
const exeName = (v) => 'Taller-Canamo-' + v + '-Windows-x64.exe';

export function checkVersion(bump = false) {
  const v = version();
  assert.match(v, semver);
  const parts = v.split('.').map(Number);
  parts[2]++;
  const next = parts.join('.');
  const patterns = [
    ['package.json', /"version": "([^"]+)"/],
    [
      'package-lock.json',
      /"version": "([^"]+)"/,
      /"": \{\s*"name": "taller-canamo",\s*"version": "([^"]+)"/,
    ],
    ['src-tauri/tauri.conf.json', /"version": "([^"]+)"/],
    ['src-tauri/Cargo.toml', /^version = "([^"]+)"/m],
    ['src-tauri/Cargo.lock', /name = "taller-canamo"\s+version = "([^"]+)"/],
    ['pyproject.toml', /^version = "([^"]+)"/m],
    ['backend/taller/__init__.py', /__version__ = "([^"]+)"/],
    ['backend/taller/release-policy.json', /"application_version": "([^"]+)"/],
  ];
  const files = patterns.map(([file, ...rules]) => {
    let text = read(file);
    for (const rule of rules) {
      assert.equal(text.match(rule)?.[1], v, 'Versión incoherente en ' + file);
      text = text.replace(rule, (match) => match.replace(v, next));
    }
    return [file, text];
  });
  const conf = json('src-tauri/tauri.conf.json').plugins.updater;
  assert.equal(conf.requireSignedVersion, true);
  assert.deepEqual(conf.endpoints, [base + '/latest/download/latest.json']);
  if (bump) for (const [file, text] of files) writeFileSync(file, text);
  return bump ? next : v;
}

export function wantsBuild(v, tags) {
  assert.match(v, semver);
  const versions = tags
    .filter((s) => s.startsWith('v'))
    .map((s) => s.slice(1))
    .filter((s) => semver.test(s));
  const order = (x, y) =>
    x
      .split('.')
      .map((part, i) => Number(part) - Number(y.split('.')[i]))
      .find(Boolean) ?? 0;
  assert(!versions.some((tag) => order(tag, v) > 0), 'Ya existe una versión posterior');
  return !versions.includes(v);
}

export function verifySignature(data, signature, key, v, filename) {
  // Minisign ED prehash plus the global signature covering the trusted comment.
  const decode = (s) => Buffer.from(s, 'base64');
  const publicBytes = decode(decode(key).toString().split('\n')[1]);
  const [, encoded, comment, global] = decode(signature).toString().trim().split(/\r?\n/);
  const sig = decode(encoded);
  assert.equal(sig.length, 74);
  assert.equal(publicBytes.length, 42);
  assert.equal(sig.subarray(0, 2).toString(), 'ED');
  assert(sig.subarray(2, 10).equals(publicBytes.subarray(2, 10)));
  const pub = createPublicKey({
    type: 'spki',
    format: 'der',
    key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), publicBytes.subarray(10)]),
  });
  assert(
    verify(null, createHash('blake2b512').update(data).digest(), pub, sig.subarray(10)),
    'Firma de instalador incorrecta',
  );
  const prefix = 'trusted comment: ';
  assert(comment.startsWith(prefix));
  const trusted = comment.slice(prefix.length);
  assert(
    verify(null, Buffer.concat([sig.subarray(10), Buffer.from(trusted)]), pub, decode(global)),
    'Firma de versión incorrecta',
  );
  const fields = trusted.split('\t');
  assert.deepEqual(
    fields.slice(1),
    ['file:' + filename, 'version:' + v],
    'La firma corresponde a otra versión',
  );
}

export function stage(source, folder, v) {
  const report = (name) => json(join(source, 'reports', name + '.json'));
  const manifest = report('windows-artifacts');
  const installed = report('windows-installed-sidecar');
  const desktop = report('desktop/result');
  assert.equal(manifest.target, 'x86_64-pc-windows-msvc');
  assert.equal(manifest.embedded_release_policy.edition, 'release_candidate');
  assert.equal(installed.details.version, v);
  assert(installed.ok && desktop.ok && desktop.checks.length >= 5 && report('quality/result').ok);
  assert(report('desktop/webview-debug-policy').restored);
  const setups = manifest.artifacts.filter((a) => a.path.endsWith('-setup.exe'));
  assert.equal(setups.length, 1);
  const setup = setups[0],
    name = basename(setup.path.replaceAll('\\', '/'));
  assert.equal(name, 'Talleres El Canamo - Desarrollo_' + v + '_x64-setup.exe');
  const exe = join(source, 'src-tauri/target/release/bundle/nsis', name);
  assert.equal(setup.sha256, sha(exe));
  assert.equal(
    installed.artifacts.find((a) => a.path.endsWith('-setup.exe'))?.sha256,
    setup.sha256,
  );
  for (const file of [
    'package.json',
    'src-tauri/tauri.conf.json',
    'src-tauri/Cargo.lock',
    'backend/taller/release-policy.json',
  ]) {
    assert.equal(manifest.source_hashes[file], sha(file));
  }
  mkdirSync(folder);
  copyFileSync(exe, join(folder, exeName(v)));
}

export function finish(folder, v) {
  const filename = exeName(v);
  const file = join(folder, filename);
  const signature = read(file + '.sig').trim();
  verifySignature(
    readFileSync(file),
    signature,
    json('src-tauri/tauri.conf.json').plugins.updater.pubkey,
    v,
    filename,
  );
  const manifest = {
    version: v,
    notes: 'Talleres El Cáñamo · Edición de pruebas. Sin emisión fiscal real.',
    pub_date: new Date().toISOString(),
    platforms: { 'windows-x86_64': { url: base + '/download/v' + v + '/' + filename, signature } },
  };
  writeFileSync(join(folder, 'latest.json'), JSON.stringify(manifest, null, 2) + '\n');
  writeFileSync(join(folder, 'SHA256SUMS.txt'), sha(file) + '  ' + filename + '\n');
}

export function publish(folder, v, run = cli) {
  const gh = (...args) => run('release', ...args, '--repo', slug);
  const tag = 'v' + v;
  const commit = process.env.GITHUB_SHA;
  assert.match(commit, /^[0-9a-f]{40}$/);
  assert.equal(process.env.GITHUB_REPOSITORY, slug);
  assert.equal(process.env.GITHUB_REF, 'refs/heads/main');
  assert.equal(process.env.GITHUB_EVENT_NAME, 'push');
  const assets = [exeName(v), exeName(v) + '.sig', 'latest.json', 'SHA256SUMS.txt'];
  assert.deepEqual(readdirSync(folder).sort(), [...assets].sort());
  assert.match(v, semver);
  const releases = 'repos/' + slug + '/releases';
  const findId = () =>
    run(
      'api',
      releases + '?per_page=100',
      '--paginate',
      '--jq',
      '.[] | select(.tag_name=="' + tag + '") | .id',
    );
  let releaseId = findId();
  const release = () => {
    assert.match(releaseId, /^[1-9]\d*$/, 'Falta un borrador único de esta versión.');
    const item = JSON.parse(run('api', releases + '/' + releaseId));
    assert.equal(item.tag_name, tag);
    return { isDraft: item.draft, targetCommitish: item.target_commitish, assets: item.assets };
  };
  const live = () => run('api', 'repos/' + slug + '/commits/main', '--jq', '.sha');
  assert.equal(live(), commit, 'main ha avanzado, se cancela la publicación');
  if (!releaseId) {
    // The releases list may still be cached just after creation. Read the ID
    // returned by GitHub instead of rediscovering the new draft in that list.
    releaseId = run(
      'api',
      releases,
      '--method',
      'POST',
      '-f',
      'tag_name=' + tag,
      '-f',
      'target_commitish=' + commit,
      '-F',
      'draft=true',
      '-f',
      'name=Talleres El Cáñamo ' + v + ' · Windows x64 (ensayo)',
      '-f',
      'body=Edición de consulta y pruebas. Sin datos del taller ni emisión fiscal real. Cierra la aplicación antes de instalar manualmente. El actualizador comprueba la firma y la versión.',
      '--jq',
      '.id',
    );
  } else {
    const existing = release();
    assert(
      existing.isDraft && existing.targetCommitish === commit,
      'No se sustituye una versión publicada o de otro commit.',
    );
    assert(existing.assets.every((a) => assets.includes(a.name)));
  }
  for (const name of assets) {
    const info = release();
    assert(info.isDraft && info.targetCommitish === commit);
    const uploaded = info.assets.find((a) => a.name === name);
    if (uploaded?.digest === 'sha256:' + sha(join(folder, name))) continue;
    if (uploaded) {
      // Only a retry of the same draft may replace regenerated metadata.
      assert(
        !name.endsWith('.exe') || uploaded.state === 'starter',
        'El borrador ya contiene un instalador diferente.',
      );
      assert(Number.isSafeInteger(uploaded.id));
      run('api', '-X', 'DELETE', releases + '/assets/' + uploaded.id);
    }
    gh('upload', tag, join(folder, name));
  }
  let done = release();
  for (
    let n = 0;
    n < 4 &&
    done.isDraft &&
    (done.assets.length < assets.length || done.assets.some((a) => !a.digest));
    n++
  ) {
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1000 * (n + 1));
    done = release();
  }
  assert(done.isDraft && done.targetCommitish === commit && done.assets.length === assets.length);
  for (const name of assets)
    assert.equal(
      done.assets.find((a) => a.name === name)?.digest,
      'sha256:' + sha(join(folder, name)),
    );
  assert.equal(live(), commit);
  gh('edit', tag, '--draft=false', '--latest');
  console.log(base + '/tag/' + tag);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const mode = process.argv[2];
  const v = checkVersion(mode === 'bump');
  const folder = 'release-files';
  if (mode === 'bump' || mode === 'version') console.log(v);
  else if (mode === 'plan') {
    const tags = execFileSync('git', ['tag', '--list', 'v*'], { encoding: 'utf8' }).split('\n');
    console.log('build=' + wantsBuild(v, tags));
  } else if (mode === 'stage') stage('candidate', folder, v);
  else if (mode === 'finish') finish(folder, v);
  else if (mode === 'publish') publish(folder, v);
  else throw Error('Usa bump, version, plan, stage, finish o publish');
}
