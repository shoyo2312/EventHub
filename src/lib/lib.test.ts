import { describe, expect, test } from 'vitest'
import { ApiError, explain, fieldError } from '../api/client'
import { duration, fromInput, toInput } from './format'
import { linkToken, safeNext } from './links'
import { once } from './scan'
import { letters, lost, sections, type SeatMap } from './seats'
import { pricedSections } from './shows'

const map: SeatMap = {
  show_id: 's',
  as_of: '2026-12-24T00:00:00+07:00',
  categories: [
    { id: 'vip', name: 'VIP', price: 2 },
    { id: 'std', name: 'Thường', price: 1 },
  ],
  sections: [
    {
      section: 'A',
      rows: [
        { row_label: '1', seats: ['a1', 'a2'].map((id, i) => seat(id, i, 'vip')) },
        { row_label: '2', seats: [seat('a3', 0, 'vip', 'SOLD')] },
      ],
    },
    { section: 'B', rows: [{ row_label: '1', seats: ['b1', 'b2'].map((id, i) => seat(id, i, 'std')) }] },
  ],
}
function seat(seat_id: string, i: number, category_id: string, status = 'AVAILABLE') {
  return { seat_id, number: i + 1, category_id, status }
}

describe('seats', () => {
  test('letters follow the order of the map', () => expect(letters(map)).toBe('AASAA'))

  test('each section reads its own part of the status', () => {
    const [a, b] = sections(map, 'AHSAB')
    expect([a?.free, a?.total, a?.category?.name]).toEqual([1, 3, 'VIP'])
    expect([b?.free, b?.total, b?.category?.name]).toEqual([1, 2, 'Thường'])
    expect(b?.rows[0]?.start).toBe(3)
  })

  test('only picked seats that are no longer free are lost', () => {
    expect([...lost(map, 'AHSAB', ['a1', 'a2', 'b2'])]).toEqual(['a2', 'b2'])
    expect(lost(map, 'AAAAA', ['a1']).size).toBe(0)
  })
})

describe('links', () => {
  test.each([
    ['/orders/1?x=2', '/orders/1?x=2'],
    [null, '/'],
    ['https://evil.example/', '/'],
    ['//evil.example', '/'],
    ['/\\evil.example', '/'],
    ['/\t/evil.example', '/'],
    ['javascript:alert(1)', '/'],
    ['orders', '/'],
  ])('after signing in, %s leads to %s', (next, path) => expect(safeNext(next)).toBe(path))

  test('the token is read from the fragment first, then from the query', () => {
    expect(linkToken({ hash: '#token=new', search: '?token=old' })).toBe('new')
    expect(linkToken({ hash: '', search: '?token=old' })).toBe('old')
    expect(linkToken({ hash: '#top', search: '' })).toBeNull()
  })
})

test('durations', () => {
  expect([duration(599.6), duration(59), duration(3661), duration(-5)]).toEqual([
    '10:00',
    '00:59',
    '1:01:01',
    '00:00',
  ])
})

test('errors are explained in Vietnamese, with the wait or the seats left', () => {
  expect(explain(new ApiError(429, 'RATE_LIMITED', '', {}, 900))).toContain('15 phút')
  expect(explain(new ApiError(422, 'PURCHASE_LIMIT_EXCEEDED', '', { remaining: 2 }))).toContain('2 vé')
  expect(explain(new ApiError(500, 'INTERNAL_ERROR', 'x', {}, null, 'abc'))).toContain('abc')
  const invalid = new ApiError(422, 'VALIDATION_ERROR', '', {
    fields: [{ loc: ['body', 'password'], message: 'too common' }],
  })
  expect(fieldError(invalid, 'password')).toContain('10 ký tự')
  expect(fieldError(invalid, 'email')).toBeUndefined()
})

describe('organizer', () => {
  test('a time typed in a form is Vietnam time, and comes back the same', () => {
    expect(new Date(fromInput('2027-01-02T20:00')).toISOString()).toBe('2027-01-02T13:00:00.000Z')
    expect(toInput('2027-01-02T17:30:00Z')).toBe('2027-01-03T00:30')
  })

  test('every section belongs to one category, the first unless chosen', () => {
    const two = [
      { name: ' VIP ', price: '200' },
      { name: 'Thường', price: '100' },
    ]
    const ok = pricedSections(two, ['A', 'B', 'C'], { B: 1 })
    expect(ok.problem).toBeNull()
    expect(ok.categories).toEqual([
      { name: 'VIP', price: 200, sections: ['A', 'C'] },
      { name: 'Thường', price: 100, sections: ['B'] },
    ])
    expect(pricedSections(two, ['A'], {}).problem).toContain('Thường')
    expect(pricedSections([two[0]!, two[0]!], ['A', 'B'], { B: 1 }).problem).toContain('cùng tên')
  })
})

test('a ticket held in front of the camera counts once, and again only after it was gone', () => {
  const fresh = once()
  expect(fresh('a', 0, false)).toBe(true)
  for (let t = 100; t <= 10_000; t += 100) expect(fresh('a', t, false)).toBe(false)
  expect(fresh('b', 10_100, true)).toBe(false) // a refusal is still on the screen
  expect(fresh('b', 10_200, false)).toBe(true) // so this one was not lost
  expect(fresh('b', 13_500, false)).toBe(true) // gone for 3 seconds: maybe a copy
})
