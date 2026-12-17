// 9E E4: the staff tour is public, and every picture it shows exists in public/tour/.
/// <reference types="node" />
import { existsSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { mockApi, renderAt } from '../test/render'
import { TOUR } from './StaffTour'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

describe('staff tour', () => {
  it('opens without an account and shows every screen with a caption', async () => {
    mockApi({})
    renderAt('/demo/staff-tour')
    expect(await screen.findByRole('heading', { level: 1, name: 'What coordinators see' })).toBeInTheDocument()
    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(TOUR.length)
    for (const [i, item] of TOUR.entries()) {
      const img = within(items[i]).getByRole('img')
      expect(img).toHaveAttribute('src', `/tour/${item.shot}-pc.webp`)
      expect(within(items[i]).getByText(item.caption)).toBeInTheDocument()
    }
    expect(window.location.pathname).toBe('/demo/staff-tour') // not sent to a login page
  })

  it('every picture is in public/tour, small, for phone and PC', () => {
    for (const { shot } of TOUR) {
      for (const size of ['pc', 'phone']) {
        const file = join(__dirname, '..', '..', 'public', 'tour', `${shot}-${size}.webp`)
        expect(existsSync(file), file).toBe(true)
        expect(statSync(file).size).toBeLessThan(150_000)
      }
    }
  })

  it('the start page links to it', async () => {
    mockApi({})
    renderAt('/')
    expect(await screen.findByRole('link', { name: /a tour of the staff screens/ })).toHaveAttribute('href', '/demo/staff-tour')
  })
})
