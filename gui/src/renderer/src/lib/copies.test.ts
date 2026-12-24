import assert from 'node:assert/strict'
import { test } from 'node:test'
import { foldCopies } from './copies.ts'

const d = (sha: string, copy_of: string | null = null) => ({ sha, copy_of })

test('copies are listed behind the earliest document, wherever it sits in the order', () => {
  const { rows, copiesOf } = foldCopies([d('c2', 'a'), d('b'), d('a'), d('c1', 'a')])
  assert.deepEqual(rows.map((r) => r.sha), ['b', 'a'])
  assert.deepEqual([...copiesOf], [['a', 2]])
})

test('when a filter left the earliest out, the first copy stands for the others', () => {
  const { rows, copiesOf } = foldCopies([d('c2', 'a'), d('c1', 'a')])
  assert.deepEqual(rows.map((r) => r.sha), ['c2'])
  assert.equal(copiesOf.get('c2'), 1)
})

test('documents with no copies are left alone', () => {
  const { rows, copiesOf } = foldCopies([d('a'), d('b')])
  assert.equal(rows.length, 2)
  assert.equal(copiesOf.size, 0)
})
