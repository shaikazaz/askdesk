// The browser tab's title for every page: "Past chats - AskDesk".
import { useEffect } from 'react'
import { matchPath, useLocation } from 'react-router'

const TITLES: readonly (readonly [string, string])[] = [
  ['/', 'Log in'],
  ['/w/:slug/login', 'Log in'],
  ['/w/:slug/signup', 'Create an account'],
  ['/w/:slug/forgot-password', 'Reset your password'],
  ['/verify-email', 'Confirm your email'],
  ['/reset-password', 'Choose a new password'],
  ['/demo', 'Demo'],
  ['/privacy', 'Privacy'],
  ['/chat', 'Ask'],
  ['/past-chats', 'Past chats'],
  ['/documents', 'Documents'],
  ['/documents/:id', 'Document'],
  ['/documents/:id/manage', 'Manage a document'],
  ['/answer-check', 'Check an answer'],
  ['/account', 'Account'],
  ['/setup-2fa', 'Two-factor authentication'],
]

export function titleFor(path: string): string {
  // the public demo server's home page is the demo (pages/auth.tsx, HomePage)
  if (path === '/' && import.meta.env.VITE_PUBLIC_DEMO === 'true') return titleFor('/demo')
  const found = TITLES.find(([pattern]) => matchPath(pattern, path))
  return `${found ? found[1] : 'Page not found'} - AskDesk`
}

export function usePageTitle(): void {
  const { pathname } = useLocation()
  useEffect(() => {
    document.title = titleFor(pathname)
  }, [pathname])
}
