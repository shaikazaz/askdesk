// All pages. Students get the chat, their past chats, the documents and their account in the
// first file they download. Staff pages are separate files, loaded only when staff open them.
// That is for speed, not for safety: the API checks the role on every request.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Suspense, lazy, useState } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router'
import { ReauthProvider } from './auth/Reauth'
import { hasAccount, isStaff, useMe, useSessionEndedHandler } from './auth/session'
import { RequireAuth } from './components/AppShell'
import { ErrorBoundary } from './components/ErrorBoundary'
import { usePageTitle } from './components/pageTitle'
import { SkeletonRows } from './components/ui'
import {
  DemoPage,
  ForgotPasswordPage,
  HomePage,
  LoginPage,
  NotFoundPage,
  ResetPasswordPage,
  SignupPage,
  VerifyEmailPage,
} from './pages/auth'
import { ChatPage } from './pages/Chat'
import { DocumentPage, StudentDocuments } from './pages/Documents'
import { PastChatsPage } from './pages/PastChats'

const StaffDocuments = lazy(() => import('./pages/StaffDocuments').then((m) => ({ default: m.StaffDocuments })))
const ManageDocumentPage = lazy(() => import('./pages/DocumentDetail').then((m) => ({ default: m.DocumentDetailPage })))
const AnswerCheckPage = lazy(() => import('./pages/AnswerCheck').then((m) => ({ default: m.AnswerCheckPage })))
const AccountPage = lazy(() => import('./pages/Account').then((m) => ({ default: m.AccountPage })))
const SetupTwoFactorPage = lazy(() => import('./pages/Account').then((m) => ({ default: m.SetupTwoFactorPage })))
const PrivacyPage = lazy(() => import('./pages/Privacy').then((m) => ({ default: m.PrivacyPage })))

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // ApiErrors are shown on the page; a 4xx is not worth retrying.
      queries: { retry: 1, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  })
}

// One Documents page: students read, staff also upload and manage.
function DocumentsPage() {
  const { data: me } = useMe()
  return isStaff(me) ? <StaffDocuments /> : <StudentDocuments />
}

// Old links to the library keep working (saved chats, bookmarks).
function OldLibraryLink() {
  const { documentId } = useParams()
  return <Navigate to={`/documents/${documentId}${useLocation().search}`} replace />
}

const LOADING = (
  <div className="p-4">
    <SkeletonRows label="Loading the page" />
  </div>
)

export function AppRoutes() {
  useSessionEndedHandler()
  usePageTitle()
  return (
    <>
      <ReauthProvider />
      <Suspense fallback={LOADING}>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/w/:slug/login" element={<LoginPage />} />
          <Route path="/w/:slug/signup" element={<SignupPage />} />
          <Route path="/w/:slug/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/verify-email" element={<VerifyEmailPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />
          <Route path="/demo" element={<DemoPage />} />
          <Route path="/privacy" element={<PrivacyPage />} />
          <Route element={<RequireAuth />}>
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/past-chats" element={<PastChatsPage />} />
            <Route path="/documents" element={<DocumentsPage />} />
            <Route path="/documents/:documentId" element={<DocumentPage />} />
            <Route path="/account" element={<AccountPage />} />
            <Route path="/library" element={<Navigate to="/documents" replace />} />
            <Route path="/library/:documentId" element={<OldLibraryLink />} />
          </Route>
          <Route element={<RequireAuth allow={hasAccount} />}>
            <Route path="/setup-2fa" element={<SetupTwoFactorPage />} />
            {/* emails that were sent before link here */}
            <Route path="/devices" element={<Navigate to="/account" replace />} />
            <Route path="/security" element={<Navigate to="/account" replace />} />
          </Route>
          <Route element={<RequireAuth allow={isStaff} />}>
            <Route path="/documents/:documentId/manage" element={<ManageDocumentPage />} />
            <Route path="/answer-check" element={<AnswerCheckPage />} />
          </Route>
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Suspense>
    </>
  )
}

export default function App({ client }: { client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? makeQueryClient())
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <AppRoutes />
      </QueryClientProvider>
    </ErrorBoundary>
  )
}
