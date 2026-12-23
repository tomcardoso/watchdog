import assert from 'node:assert/strict'
import { test } from 'node:test'
import { withoutGenerated } from './documentNote.ts'

const NOTE = `# Lease
**Source file:** [[morgue/acme/lease.pdf]]

**Full text:** [[morgue/acme/lease.md]]

## Summary

A lease of a warehouse.

## Key facts

- Rent is $4,000. (p. 2)

## Entities mentioned

- [[entities/organization/acme|Acme]]
`

test('a note Watchdog wrote leaves nothing to repeat', () => {
  assert.equal(withoutGenerated(NOTE), '')
})

test('a section the reporter added is kept', () => {
  assert.equal(withoutGenerated(NOTE + '\n## Calls\n\nAsk the landlord.\n'), '## Calls\n\nAsk the landlord.')
})
