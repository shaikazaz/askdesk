import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { Route, Routes } from 'react-router'
import { hasAccount, isAdmin, isStaff, useSessionEndedHandler } from './auth/session'
import { ReauthProvider } from './auth/Reauth'
import { RequireAuth } from './components/AppShell'
import { AdminUsersPage } from './pages/AdminUsers'
import { ApprovalsPage } from './pages/Approvals'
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
import { CollegeSettingsPage } from './pages/CollegeSettings'
import { DocumentDetailPage } from './pages/DocumentDetail'
import { DocumentsPage } from './pages/Documents'
import { EscalationDetailPage } from './pages/EscalationDetail'
import { EscalationQueuePage } from './pages/EscalationQueue'
import { KnowledgeGapsPage } from './pages/KnowledgeGaps'
import { GlossaryPage } from './pages/Glossary'
import { InsightsPage } from './pages/Insights'
import { AnswerCheckPage } from './pages/AnswerCheck'
import { MyEscalationsPage } from './pages/MyEscalations'
import { PrivacyPage } from './pages/Privacy'
import { ActivityLogPage } from './pages/ActivityLog'
import { LibraryDocumentPage, LibraryPage } from './pages/Library'
import { OverviewPage } from './pages/Overview'
import { PastChatsPage } from './pages/PastChats'
import { StaffTourPage } from './pages/StaffTour'
import { DevicesPage, SecurityPage, SetupTwoFactorPage } from './pages/Security'
import { VerifiedAnswersPage } from './pages/VerifiedAnswers'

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
    <>
      <ReauthProvider />
      <Routes>
      <Route path="/" element={<StartPage />} />
      <Route path="/w/:slug/login" element={<LoginPage />} />
      <Route path="/w/:slug/signup" element={<SignupPage />} />
      <Route path="/w/:slug/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/privacy" element={<PrivacyPage />} />
      <Route path="/demo/staff-tour" element={<StaffTourPage />} />
      <Route element={<RequireAuth />}>
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/past-chats" element={<PastChatsPage />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/library/:documentId" element={<LibraryDocumentPage />} />
      </Route>
      <Route element={<RequireAuth allow={hasAccount} />}>
        <Route path="/my-escalations" element={<MyEscalationsPage />} />
        <Route path="/setup-2fa" element={<SetupTwoFactorPage />} />
        <Route path="/devices" element={<DevicesPage />} />
        <Route path="/security" element={<SecurityPage />} />
      </Route>
      <Route element={<RequireAuth allow={isStaff} />}>
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/documents" element={<DocumentsPage />} />
        <Route path="/documents/:documentId" element={<DocumentDetailPage />} />
        <Route path="/escalations" element={<EscalationQueuePage />} />
        <Route path="/escalations/:escalationId" element={<EscalationDetailPage />} />
        <Route path="/approvals" element={<ApprovalsPage />} />
        <Route path="/verified-answers" element={<VerifiedAnswersPage />} />
        <Route path="/knowledge-gaps" element={<KnowledgeGapsPage />} />
        <Route path="/glossary" element={<GlossaryPage />} />
        <Route path="/insights" element={<InsightsPage />} />
        <Route path="/answer-check" element={<AnswerCheckPage />} />
      </Route>
      <Route element={<RequireAuth allow={isAdmin} />}>
        <Route path="/admin/users" element={<AdminUsersPage />} />
        <Route path="/admin/activity" element={<ActivityLogPage />} />
        <Route path="/admin/college" element={<CollegeSettingsPage />} />
      </Route>
      <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </>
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
