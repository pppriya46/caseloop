import { render, screen } from '@testing-library/react'
import { ErrorBoundary } from './error-boundary'

function Boom(): never {
  throw new Error('viewer exploded')
}

it('contains a crash to its own part of the page', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  render(
    <div>
      <p>issues still here</p>
      <ErrorBoundary compact title="The document viewer couldn't load."><Boom /></ErrorBoundary>
    </div>,
  )
  expect(screen.getByText('issues still here')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent("The document viewer couldn't load.")
})
