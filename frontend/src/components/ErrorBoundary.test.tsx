import { render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ErrorBoundary } from './ErrorBoundary'

afterEach(() => vi.restoreAllMocks())

function Broken(): never {
  throw new Error('secret detail of the crash')
}

it('a crashed page shows a way back, and no technical details', () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  render(
    <ErrorBoundary>
      <Broken />
    </ErrorBoundary>,
  )
  expect(screen.getByRole('heading', { name: 'This page stopped working' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeEnabled()
  expect(screen.queryByText(/secret detail/)).toBeNull()
})

it('shows the page when nothing is wrong', () => {
  render(<ErrorBoundary>All fine</ErrorBoundary>)
  expect(screen.getByText('All fine')).toBeInTheDocument()
})
