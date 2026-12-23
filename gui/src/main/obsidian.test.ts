// Unit tests for the "restart Obsidian" warning (#843, D418). Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { earliestStart, needsRestart, obsidianElapsedFromPs, parseElapsed, vaultAddedAt, withVault } from './obsidian.ts'

const config = JSON.stringify({
  vaults: {
    a1: { path: '/Users/r/Investigations/One', ts: 1000, open: true },
    b2: { path: '/Users/r/Investigations/Two', ts: 5000 },
    c3: { path: '/Users/r/Investigations/Two/', ts: 7000 },
    d4: { path: '/Users/r/Investigations/Bad' }
  }
})

test('reads when a vault was added, the latest of duplicate entries', () => {
  assert.equal(vaultAddedAt(config, '/Users/r/Investigations/One', 'linux'), 1000)
  assert.equal(vaultAddedAt(config, '/Users/r/Investigations/Two', 'linux'), 7000)
})

test('a vault not listed, listed without a time, or an unreadable list gives null', () => {
  assert.equal(vaultAddedAt(config, '/Users/r/Investigations/Three', 'linux'), null)
  assert.equal(vaultAddedAt(config, '/Users/r/Investigations/Bad', 'linux'), null)
  assert.equal(vaultAddedAt('not json', '/x', 'linux'), null)
  assert.equal(vaultAddedAt('{}', '/x', 'linux'), null)
})

test('paths compare without case on macOS and Windows, with case on Linux', () => {
  assert.equal(vaultAddedAt(config, '/users/r/investigations/one', 'darwin'), 1000)
  assert.equal(vaultAddedAt(config, '/users/r/investigations/one', 'linux'), null)
})

test('parses ps elapsed times', () => {
  assert.equal(parseElapsed('05:07'), 307)
  assert.equal(parseElapsed('01:00:00'), 3600)
  assert.equal(parseElapsed('2-03:04:05'), 2 * 86400 + 3 * 3600 + 4 * 60 + 5)
  assert.equal(parseElapsed('soon'), null)
})

test('finds the main Obsidian process on macOS, not its helpers', () => {
  const ps = [
    '   10:00 /Applications/Obsidian.app/Contents/MacOS/Obsidian',
    '01:00:00 /Applications/Obsidian.app/Contents/Frameworks/Obsidian Helper (Renderer).app/Contents/MacOS/Obsidian Helper (Renderer)',
    '02:00:00 /Applications/Safari.app/Contents/MacOS/Safari'
  ].join('\n')
  assert.equal(obsidianElapsedFromPs(ps), 600)
})

test('takes the longest-running obsidian process on Linux', () => {
  assert.equal(obsidianElapsedFromPs('  09:59 obsidian\n  10:00 obsidian\n 1-00:00:00 bash'), 600)
  assert.equal(obsidianElapsedFromPs('  10:00 bash\n'), null)
})

test('reads the earliest start time from PowerShell', () => {
  assert.equal(earliestStart('2026-12-14T16:00:00.0000000Z\r\n2026-12-14T15:00:00.0000000Z\r\n'), Date.parse('2026-12-14T15:00:00Z'))
  assert.equal(earliestStart(''), null)
})

test('warns only when Obsidian started before the vault was added', () => {
  const start = Date.parse('2026-12-14T15:00:00Z')
  assert.equal(needsRestart(start + 3_600_000, start), true)
  assert.equal(needsRestart(start - 3_600_000, start), false)
  assert.equal(needsRestart(start + 30_000, start), false) // within the minute's slack
  assert.equal(needsRestart(null, start), false)
  assert.equal(needsRestart(start + 3_600_000, null), false) // Obsidian not running
})

test('a vault missing from the list is added, keeping every other entry and key (D483)', () => {
  const text = JSON.stringify({ vaults: { a1: { path: '/Users/r/Investigations/One', ts: 1000, open: true } }, frame: 'hidden' })
  const next = withVault(text, '/Users/r/Investigations/New', 'ff00', 9000, 'darwin')
  assert.ok(next)
  const data = JSON.parse(next)
  assert.deepEqual(data.vaults.ff00, { path: '/Users/r/Investigations/New', ts: 9000 })
  assert.deepEqual(data.vaults.a1, { path: '/Users/r/Investigations/One', ts: 1000, open: true })
  assert.equal(data.frame, 'hidden')
  assert.equal(vaultAddedAt(next, '/Users/r/Investigations/New', 'darwin'), 9000)
})

test('a listed vault, or a list Watchdog cannot read, is left alone', () => {
  const text = JSON.stringify({ vaults: { a1: { path: '/Users/r/Investigations/One', ts: 1000 } } })
  assert.equal(withVault(text, '/users/r/investigations/one/', 'ff00', 9000, 'darwin'), null)
  assert.equal(withVault('not json', '/x', 'ff00', 9000, 'linux'), null)
  assert.equal(withVault('[]', '/x', 'ff00', 9000, 'linux'), null)
  assert.equal(withVault('{"vaults": []}', '/x', 'ff00', 9000, 'linux'), null)
  assert.ok(withVault('{}', '/x', 'ff00', 9000, 'linux'))
})
