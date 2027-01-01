import { describe, expect, it } from 'vitest'
import { apiProxy, stripApiPrefix } from './proxy.ts'

describe('dev proxy', () => {
  it('strips the /api prefix', () => {
    expect(stripApiPrefix('/api/health')).toBe('/health')
    expect(stripApiPrefix('/api/w/cse/documents?x=1')).toBe('/w/cse/documents?x=1')
    expect(stripApiPrefix('/api')).toBe('/')
  })

  it('does not touch paths that only start with "api"', () => {
    expect(stripApiPrefix('/apidocs')).toBe('/apidocs')
  })

  it('only matches /api and /api/...', () => {
    const [pattern] = Object.keys(apiProxy('http://api:8000'))
    const re = new RegExp(pattern)
    expect(re.test('/api/health')).toBe(true)
    expect(re.test('/api')).toBe(true)
    expect(re.test('/apidocs')).toBe(false)
    expect(re.test('/')).toBe(false)
  })
})
