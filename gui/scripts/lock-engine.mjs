// Writes the engine's version lists: every Python library the app installs, at one exact version
// with the fingerprints of its files, for each platform a release ships for
// (engine-versions/<platform>/requirements.txt). The app installs from these and nothing else
// (src/main/engine.ts), so what a reporter gets is what the Reading check read four files with.
//
//   node scripts/lock-engine.mjs              # add what pyproject.toml now needs, change nothing else
//   node scripts/lock-engine.mjs --upgrade    # move every library to its newest allowed version
//   node scripts/lock-engine.mjs --only mac-arm64,mac-x64
//
// Windows' and Linux's PyTorch comes from download.pytorch.org, which this has to reach. The Update
// engine versions workflow runs it and opens the pull request; see engine-versions/README.md.
//
// It takes only ready-made builds (a reporter's computer has no compiler), and no version less than
// a week old, since a hijacked release is usually found and withdrawn within days. PyTorch's own
// index gives no dates, so its packages are exempt; Anthropic's two are as well, because a new
// Claude model needs their newest release on the day.

import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const COOLDOWN = '7 days'
const NO_COOLDOWN = ['torch', 'torchvision', 'anthropic', 'claude-agent-sdk']
const PYTHON = '3.12' // engine.ts's PYTHON_VERSION

// GLiNER 0.2.30 caps transformers below the release that fixed GHSA-p9cj-vqc4-6qf6, though it runs on
// it. Drop this once the lists hold GLiNER 0.2.31, which allows it.
const TRANSFORMERS = 'transformers>=5.25,<6'

// The oldest macOS each list runs on is MACOS_MIN in engine.ts: ready-made builds stop there.
export const PLATFORMS = {
  'mac-arm64': { uv: 'aarch64-apple-darwin', macos: '14.0', overrides: [TRANSFORMERS] },
  // PyTorch's last build for an Intel Mac (2.2.2) was made for NumPy 1 and can't use NumPy 2, which
  // py3langid asks for but doesn't need, nor transformers 5. docling-parse and cryptography have no
  // current build for one either, so they are left out (a requirement no computer meets): Docling
  // opens PDFs with pypdfium2 instead (preprocess.py), and nothing Watchdog runs uses the other.
  // `overrides` replaces what every library asks for; `constraints` only narrows it, here to the
  // last releases that really do run on NumPy 1 and, for GLiNER, on that PyTorch.
  'mac-x64': {
    uv: 'x86_64-apple-darwin', macos: '13.0',
    overrides: ['numpy<2', 'transformers<5', ...['docling-parse', 'cryptography'].map((p) => `${p}; sys_platform == 'never'`)],
    constraints: ['scipy<1.18', 'opencv-python-headless<4.12', 'gliner<0.2.27']
  },
  'win-x64': { uv: 'x86_64-pc-windows-msvc', torch: 'cpu', overrides: [TRANSFORMERS] },
  'linux-x64': { uv: 'x86_64-unknown-linux-gnu', torch: 'cpu', overrides: [TRANSFORMERS] }
}

const here = dirname(fileURLToPath(import.meta.url))
const gui = resolve(here, '..')
const repo = resolve(gui, '..')
const args = process.argv.slice(2)
const upgrade = args.includes('--upgrade')
const only = args.includes('--only') ? args[args.indexOf('--only') + 1].split(',') : null

const os = { darwin: 'mac', linux: 'linux', win32: 'win' }[process.platform]
const bundled = join(gui, 'resources', 'bin', `${os}-${process.arch}`, process.platform === 'win32' ? 'uv.exe' : 'uv')
const uv = existsSync(bundled) ? bundled : 'uv'

function compile(inputs, output, extra, env = {}) {
  const cmd = [
    'pip', 'compile', ...inputs, '-o', output, '--python-version', PYTHON, '--generate-hashes', '--only-binary', ':all:',
    '--exclude-newer', COOLDOWN, ...NO_COOLDOWN.flatMap((p) => ['--exclude-newer-package', `${p}=false`]),
    '--annotation-style', 'line', '--no-header', '--quiet', ...(upgrade ? ['--upgrade'] : []), ...extra
  ]
  const r = spawnSync(uv, cmd, { cwd: repo, stdio: 'inherit', env: { ...process.env, UV_NO_CONFIG: '1', ...env } })
  if (r.error) throw r.error
  if (r.status !== 0) process.exit(r.status ?? 1)
}

function listed(option, lines) {
  if (!lines) return []
  const file = join(mkdtempSync(join(tmpdir(), 'wd-lock-')), 'lines.txt')
  writeFileSync(file, lines.join('\n') + '\n')
  return [option, file]
}

function head(file, text) {
  writeFileSync(file, `# ${text}\n# Written by gui/scripts/lock-engine.mjs; don't edit it by hand.\n${readFileSync(file, 'utf8')
    .replace(/^(#(?!\s+(via|from)).*\n)+/, '')
    .replace(/--override \S+/g, 'an override')
    .replace(/-c \S+/g, 'a constraint')}`)
}

for (const [key, p] of Object.entries(PLATFORMS)) {
  if (only && !only.includes(key)) continue
  const dir = join(gui, 'engine-versions', key)
  mkdirSync(dir, { recursive: true })
  const out = join(dir, 'requirements.txt')
  compile(
    ['pyproject.toml', join('gui', 'engine-versions', 'engine.in')], out,
    ['--python-platform', p.uv, ...(p.torch ? ['--torch-backend', p.torch] : []), ...listed('--overrides', p.overrides), ...listed('--constraints', p.constraints)],
    p.macos ? { MACOSX_DEPLOYMENT_TARGET: p.macos } : {}
  )
  head(out, `The libraries Watchdog's engine installs on ${key}.`)
  console.log(`${key}: ${readFileSync(out, 'utf8').match(/^[\w.-]+==/gm).length} libraries`)
}

if (!only || only.includes('capture')) {
  // The optional capture browser (engine_setup._install_capture), added from Settings on any platform.
  const out = join(repo, 'src', 'watchdog', 'gui', 'capture-requirements.txt')
  compile([join('gui', 'engine-versions', 'capture.in')], out, ['--universal'])
  head(out, 'What the optional capture browser installs.')
  console.log('capture: written')
}
