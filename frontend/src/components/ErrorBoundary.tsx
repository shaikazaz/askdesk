// If a page crashes while it is drawn, React removes the whole app and leaves a white page.
// This catches it and shows a way back. The cause goes to the browser console only.
import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Button } from './ui'

export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('A page crashed', error, info.componentStack)
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main role="alert" className="mx-auto flex min-h-dvh max-w-md flex-col items-start justify-center gap-4 px-5">
        <p className="font-serif text-xl font-semibold text-seal-800">AskDesk</p>
        <h1 className="text-3xl text-ink-900">This page stopped working</h1>
        <p className="text-ink-700">Your saved chats are safe. Reload to carry on.</p>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => window.location.reload()}>Reload</Button>
          <Button variant="secondary" onClick={() => window.location.assign('/')}>
            Go to the start
          </Button>
        </div>
      </main>
    )
  }
}
