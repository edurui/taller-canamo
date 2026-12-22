// Download exactly the public Windows updates. Never run files before signature verification.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdirSync, copyFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { checkVersion, verifySignature, wantsBuild } from './windows-release.mjs';

const version = checkVersion();
const url = 'https://github.com/edurui/taller-canamo/releases';
const pubkey = JSON.parse(readFileSync('src-tauri/tauri.conf.json', 'utf8')).plugins.updater.pubkey;
const directory = 'checked-installers';
mkdirSync(directory);

async function get(path) {
  const response = await fetch(url + path, { signal: AbortSignal.timeout(240000) });
  assert.equal(response.status, 200);
  assert(
    ['github.com', 'release-assets.githubusercontent.com'].includes(new URL(response.url).hostname),
  );
  return Buffer.from(await response.arrayBuffer());
}

async function download(v, label) {
  assert.match(v, /^\d+\.\d+\.\d+$/);
  const filename = 'Taller-Canamo-' + v + '-Windows-x64.exe';
  const base = '/download/v' + v + '/';
  const path = label === 'next' ? '/latest/download/latest.json' : base + 'latest.json';
  const manifest = JSON.parse((await get(path)).toString());
  assert.equal(manifest.version, v);
  const info = manifest.platforms['windows-x86_64'];
  assert.equal(info.url, url + base + filename);
  const binary = await get(base + filename);
  verifySignature(binary, info.signature, pubkey, v, filename);
  writeFileSync(join(directory, label + '.exe'), binary, { flag: 'wx' });
  console.log('Canal, firma y versión correctos', v);
}

const tags = execFileSync('git', ['tag', '--list', 'v*', '--sort=-version:refname'], {
  encoding: 'utf8',
}).split('\n');
const previous = tags.find((tag) => /^v\d+\.\d+\.\d+$/.test(tag) && tag !== 'v' + version);
if (previous) {
  assert(wantsBuild(version, [previous]));
  await download(previous.slice(1), 'previous');
} else {
  assert.equal(version, '0.9.2', 'Falta la versión anterior publicada.');
}
if (process.argv[2] === '--candidate') {
  assert(previous, 'La primera publicación requiere aprobación independiente.');
  // windows-release stage already matched this exact NSIS file to the build
  // manifest and installed UI evidence from the current workflow run.
  copyFileSync(
    join('release-files', 'Taller-Canamo-' + version + '-Windows-x64.exe'),
    join(directory, 'next.exe'),
  );
} else {
  await download(version, 'next');
}
writeFileSync(
  join(directory, 'versions.json'),
  JSON.stringify({ previous: previous?.slice(1) ?? '0.9.1', next: version }),
);
