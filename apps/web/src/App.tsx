import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { Route, Routes } from 'react-router'
import { isAdmin, isStaff, useSessionEndedHandler } from './auth/session'
import { RequireAuth } from './components/AppShell'
import { AdminUsersPage } from './pages/AdminUsers'
import {
  ForgotPasswordPage,
  LoginPage,
  NotFoundPage,
  ResetPasswordPage,
  SignupPage,
  StartPage,
  VerifyEmailPage,
} from './pages/auth'
import { ChatPage } from './pages/Chat'
import { DocumentDetailPage } from './pages/DocumentDetail'
import { DocumentsPage } from './pages/Documents'

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // ApiErrors are shown on the page; a 4xx is not worth retrying.
      queries: { retry: 1, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  })
}

export function AppRoutes() {
  useSessionEndedHandler()
  return (
    <Routes>
      <Route path="/" element={<StartPage />} />
      <Route path="/w/:slug/login" element={<LoginPage />} />
      <Route path="/w/:slug/signup" element={<SignupPage />} />
      <Route path="/w/:slug/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route element={<RequireAuth />}>
        <Route path="/chat" element={<ChatPage />} />
      </Route>
      <Route element={<RequireAuth allow={isStaff} />}>
        <Route path="/documents" element={<DocumentsPage />} />
        <Route path="/documents/:documentId" element={<DocumentDetailPage />} />
      </Route>
      <Route element={<RequireAuth allow={isAdmin} />}>
        <Route path="/admin/users" element={<AdminUsersPage />} />
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}

export default function App({ client }: { client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? makeQueryClient())
  return (
    <QueryClientProvider client={queryClient}>
      <AppRoutes />
    </QueryClientProvider>
  )
}
