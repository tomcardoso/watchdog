// Unit tests for the engine installer's uv commands. Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { coreInstallArgs, pinnedCore, versionListKey } from './engine.ts'

function findUv(): string | null {
  const r = spawnSync('uv', ['--version'], { encoding: 'utf8' })
  return r.status === 0 ? 'uv' : null
}

test('phase 1 names its constraint and requirement files relative to the engine folder', () => {
  const args = coreInstallArgs('/x/venv/bin/python', 'darwin')
  assert.deepEqual(args.slice(args.indexOf('-c')), ['-c', 'requirements.lock', '-r', 'core.txt'])
})

// uv 0.11 splits a `-c` path at its spaces ("File not found: .../Application"), and the engine
// folder is under "Application Support" on a Mac. Run the real command from a folder with a space.
test('phase 1 installs from an engine folder whose path has a space', { skip: !findUv() && 'uv is not installed' }, () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-engine-'))
  const dir = join(root, 'Application Support', 'engine')
  try {
    const env = { ...process.env, UV_NO_CONFIG: '1', UV_OFFLINE: '1', UV_NO_PROGRESS: '1' }
    const venv = spawnSync('uv', ['venv', '--quiet', join(dir, 'venv')], { env, encoding: 'utf8' })
    assert.equal(venv.status, 0, venv.stderr)
    writeFileSync(join(dir, 'requirements.lock'), '# nothing pinned\n')
    writeFileSync(join(dir, 'core.txt'), '# nothing to install\n')
    const python = join(dir, 'venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
    const r = spawnSync('uv', coreInstallArgs(python), { env, cwd: dir, encoding: 'utf8' })
    assert.doesNotMatch(r.stderr, /File not found/, r.stderr)
    assert.equal(r.status, 0, r.stderr)
  } finally {
    rmSync(root, { recursive: true, force: true })
  }
})

test('each platform a release ships for has a version list, and an older macOS has none', () => {
  assert.equal(versionListKey('darwin', 'arm64', '25.1.0'), 'mac-arm64')
  assert.equal(versionListKey('darwin', 'arm64', '22.6.0'), null) // macOS 13: no ready-made Docling
  assert.equal(versionListKey('darwin', 'x64', '22.6.0'), 'mac-x64')
  assert.equal(versionListKey('win32', 'x64', '10.0.26100'), 'win-x64')
  assert.equal(versionListKey('linux', 'x64', '6.8.0'), 'linux-x64')
  assert.equal(versionListKey('linux', 'arm64', '6.8.0'), null)
  for (const key of ['mac-arm64', 'mac-x64', 'win-x64', 'linux-x64']) {
    assert.ok(existsSync(new URL(`../../engine-versions/${key}/requirements.txt`, import.meta.url)), key)
  }
})

test('phase 1 installs the listed version of each core library, whatever its spelling', () => {
  const list = 'numpy==2.5.5 \\\n    --hash=sha256:aa\npillow==13.0.0 \\\n    --hash=sha256:bb\npyyaml==6.0.3 ; python_version > "3" \\\n'
  assert.deepEqual(pinnedCore(['PyYAML>=6.0', 'Pillow>=10.0', "ocrmac; sys_platform == 'darwin'", 'numpy'], list),
    ['pyyaml==6.0.3', 'pillow==13.0.0', 'numpy==2.5.5'])
})

test('a version list makes uv insist on fingerprints and ready-made builds', () => {
  const args = coreInstallArgs('/x/python', 'darwin', true)
  for (const a of ['--require-hashes', '--only-binary', '--overrides']) assert.ok(args.includes(a), a)
  assert.ok(!coreInstallArgs('/x/python', 'darwin').includes('--require-hashes'))
})
