import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import App from './App'

describe('App', () => {
  it('shows the AskDesk heading', () => {
    render(<App />)
    expect(screen.getByRole('heading', { level: 1, name: 'AskDesk' })).toBeInTheDocument()
  })

  it('has exactly one main landmark', () => {
    render(<App />)
    expect(screen.getAllByRole('main')).toHaveLength(1)
  })
})
