import assert from 'node:assert/strict'
import { test } from 'node:test'

import { BADGES, inviteUrl, places, podiumComplete, shareText, tapDriver, timeLeft, type PodiumPick } from './gameLogic.ts'

const empty: PodiumPick = { p1: null, p2: null, p3: null }

test('tapping drivers fills the podium in order and a second tap takes one out', () => {
  let step = tapDriver(empty, 1, 'p1')
  assert.deepEqual(step, { pick: { p1: 1, p2: null, p3: null }, next: 'p2' })
  step = tapDriver(step.pick, 4, step.next)
  step = tapDriver(step.pick, 16, step.next)
  assert.deepEqual(step, { pick: { p1: 1, p2: 4, p3: 16 }, next: null })
  assert.ok(podiumComplete(step.pick))
  const out = tapDriver(step.pick, 4, null)
  assert.deepEqual(out, { pick: { p1: 1, p2: null, p3: 16 }, next: 'p2' })
  assert.ok(!podiumComplete(out.pick))
})

test('a chosen slot is filled first, and a full podium swaps the active slot', () => {
  assert.deepEqual(tapDriver(empty, 7, 'p3').pick, { p1: null, p2: null, p3: 7 })
  assert.deepEqual(tapDriver({ p1: 1, p2: 2, p3: 3 }, 9, 'p2').pick, { p1: 1, p2: 9, p3: 3 })
})

test('time left until the lock', () => {
  const now = new Date('2027-03-01T10:00:00Z')
  assert.equal(timeLeft(new Date('2027-03-03T14:30:00Z'), now), '2d 4h')
  assert.equal(timeLeft(new Date('2027-03-01T13:12:00Z'), now), '3h 12m')
  assert.equal(timeLeft(new Date('2027-03-01T10:00:20Z'), now), '1m')
  assert.equal(timeLeft(new Date('2027-03-01T09:59:00Z'), now), '')
})

test('badges match the API keys', () => {
  assert.deepEqual(Object.keys(BADGES), ['first_pick', 'winner', 'perfect', 'bold', 'streak3', 'beat_ai', 'joker'])
})

test('share text, invite links and league places', () => {
  assert.match(shareText('pick', { track: 'Melbourne', podium: ['NOR', 'VER', 'LEC'] }), /NOR · VER · LEC/)
  assert.equal(inviteUrl('https://apex21.pages.dev/', 'ABCD2345'), 'https://apex21.pages.dev/join/ABCD2345')
  assert.deepEqual(places([50, 40, 40, 12]), [1, 2, 2, 4])
  assert.deepEqual(places([]), [])
})
