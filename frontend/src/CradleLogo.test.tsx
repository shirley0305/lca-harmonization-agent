import { render, screen, fireEvent } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import CradleLogo, { FULL_NAME } from './CradleLogo'

describe('CradleLogo', () => {
  it('renders an accessible CRADLE logo', () => {
    render(<CradleLogo />)
    expect(screen.getByRole('img', { name: 'CRADLE' })).toBeInTheDocument()
  })

  it('shows the full name on hover', async () => {
    render(<CradleLogo />)
    fireEvent.mouseEnter(screen.getByRole('img', { name: 'CRADLE' }))
    expect(await screen.findByText(FULL_NAME)).toBeInTheDocument()
  })
})
