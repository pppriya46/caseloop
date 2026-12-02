import { AlertTriangle, RotateCcw } from 'lucide-react'
import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Button } from './button'

type Props = { children: ReactNode; title?: string; compact?: boolean; resetKey?: unknown }
type State = { error: Error | null }

/** If a part of a page crashes, show a friendly message there; the rest keeps working. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error', error, info.componentStack)
  }

  componentDidUpdate(prev: Props) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null })
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className={this.props.compact ? 'grid h-full place-items-center p-6 text-center' : 'grid min-h-[50dvh] place-items-center p-6 text-center'}>
        <div>
          <AlertTriangle className="mx-auto size-6 text-warning" aria-hidden />
          <p className="mt-2 font-medium">{this.props.title ?? 'Something went wrong on this page.'}</p>
          <p className="mt-1 text-sm text-muted">The rest of CaseLoop still works. Try again, or reload the page.</p>
          <Button variant="secondary" size="sm" className="mt-4" onClick={() => this.setState({ error: null })}>
            <RotateCcw className="size-4" />Try again
          </Button>
        </div>
      </div>
    )
  }
}
