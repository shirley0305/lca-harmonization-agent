import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PageHeader } from './ui'

describe('Amp', () => {
  it('sets the "&" of a heading in the body font and keeps the text readable', () => {
    render(<PageHeader title="Goal & Scope" />)
    const heading = screen.getByRole('heading', { name: 'Goal & Scope' })
    const amp = heading.querySelector('span')
    expect(amp).toHaveTextContent('&')
    expect(amp?.style.fontFamily).toContain('Inter')
  })
})
