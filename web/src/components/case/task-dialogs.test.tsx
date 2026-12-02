import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Task } from '@/api/types'
import { DraftMessageDialog } from './task-dialogs'

const TASK: Task = {
  id: 't1', issue_id: 'i1', checklist_item: 'address_match', text: 'Ask for a current statement.',
  status: 'approved', approvable: false, approved_task_id: 'a1',
}

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <DraftMessageDialog task={TASK} open onOpenChange={() => {}} />
    </QueryClientProvider>,
  )
}

function mockFetch(status: number, body: unknown) {
  return vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
  )
}

afterEach(() => vi.restoreAllMocks())

describe('DraftMessageDialog', () => {
  it('drafts on open, lets the reviewer edit, and copies the edited text', async () => {
    const fetch = mockFetch(200, { text: 'Hello Maya,\n\nPlease upload a current statement.', model_id: 'fake' })
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    renderDialog()

    const box = await screen.findByLabelText('Draft message')
    expect(box).toHaveValue('Hello Maya,\n\nPlease upload a current statement.')
    expect(fetch.mock.calls[0]![0]).toContain('/tasks/t1/draft-message')

    await userEvent.type(box, ' Thanks!')
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(writeText).toHaveBeenCalledWith('Hello Maya,\n\nPlease upload a current statement. Thanks!')
  })

  it('shows a plain error when the AI is unavailable', async () => {
    mockFetch(502, { detail: 'The AI could not draft a message right now. Try again in a moment.' })
    renderDialog()
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again in a moment.')
    expect(screen.getByRole('button', { name: 'Copy' })).toBeDisabled()
  })
})
