// Unit tests for the links and command buttons in Ask Claude answers. Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chatLinks, commandFromHref } from './chatLinks.ts'

const CMDS = ['/watchdog-wiki', '/watchdog-surface', '/watchdog-query']

test('a suggested command in code or plain text becomes a command link', () => {
  const out = chatLinks('Run `/watchdog-wiki` on the related-party angle, or /watchdog-surface.', CMDS)
  assert.match(out, /\[\/watchdog-wiki\]\(wdcmd:%2Fwatchdog-wiki\)/)
  assert.match(out, /\[\/watchdog-surface\]\(wdcmd:%2Fwatchdog-surface\)\./)
})

test('a command keeps the arguments written with it', () => {
  const out = chatLinks('Try `/watchdog-wiki related-party flows`.', CMDS)
  const href = /\(wdcmd:([^)]+)\)/.exec(out)![0].slice(1, -1)
  assert.equal(commandFromHref(href), '/watchdog-wiki related-party flows')
})

test('an unknown command and a path containing one are left alone', () => {
  assert.equal(chatLinks('Use `/compact` now.', CMDS), 'Use `/compact` now.')
  assert.equal(chatLinks('See skills/watchdog-wiki.md', CMDS), 'See skills/watchdog-wiki.md')
})

test('a saved page becomes a wikilink, in code or plain text', () => {
  assert.equal(chatLinks('Filed to `queries/who-owns-lot-14.md`.', CMDS), 'Filed to [[queries/who-owns-lot-14.md|queries/who-owns-lot-14.md]].')
  assert.equal(chatLinks('- wiki/flows.md — Related-party flows', CMDS), '- [[wiki/flows.md|wiki/flows.md]] — Related-party flows')
})

test('fenced code, existing links and wikilinks are not rewritten', () => {
  const fenced = '```\n- wiki/flows.md\nRun /watchdog-surface\n```'
  assert.equal(chatLinks(fenced, CMDS), fenced)
  assert.equal(chatLinks('[[wiki/flows|Flows]]', CMDS), '[[wiki/flows|Flows]]')
  assert.equal(chatLinks('[flows](wiki/flows.md)', CMDS), '[flows](wiki/flows.md)')
})
