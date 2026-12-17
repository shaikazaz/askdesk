// Escalations, verified answers, knowledge gaps and feature flags (SPEC F1-F4) as
// TanStack Query hooks.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { type Schemas, api, unwrap } from '../api/client'

export type Escalation = Schemas['EscalationOut']
export type StaffEscalation = Schemas['StaffEscalationOut']
export type EscalationStatus = Escalation['status']
export type Verified = Schemas['VerifiedAnswerOut']
export type VerifiedDetail = Schemas['VerifiedAnswerDetailOut']
export type VerifiedStatus = Verified['status']
export type Flag = Schemas['FlagOut']

export const ESCALATIONS_KEY = ['escalations'] as const
export const VERIFIED_KEY = ['verified-answers'] as const
const FLAGS_KEY = ['feature-flags'] as const

export const ESCALATION_LABEL: Record<EscalationStatus, string> = {
  open: 'Open',
  in_progress: 'In progress',
  answered: 'Answered',
}
export const ESCALATION_TONE: Record<EscalationStatus, 'amber' | 'blue' | 'green'> = {
  open: 'amber',
  in_progress: 'blue',
  answered: 'green',
}
export const VERIFIED_LABEL: Record<VerifiedStatus, string> = {
  proposed: 'Waiting for approval',
  approved: 'Approved',
  rejected: 'Rejected',
  needs_review: 'Needs review',
  archived: 'Archived',
}
export const VERIFIED_TONE: Record<VerifiedStatus, 'blue' | 'green' | 'red' | 'amber' | 'slate'> = {
  proposed: 'blue',
  approved: 'green',
  rejected: 'red',
  needs_review: 'amber',
  archived: 'slate',
}

// --- escalations (F1) ---------------------------------------------------------------------

export function useCreateEscalation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['EscalationIn']) => unwrap(api.POST('/escalations', { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ESCALATIONS_KEY }),
  })
}

export function useMyEscalations() {
  return useQuery({
    queryKey: [...ESCALATIONS_KEY, 'mine'],
    queryFn: () => unwrap(api.GET('/me/escalations', { params: { query: { limit: 100 } } })),
  })
}

// 9C C9: "My escalations" shows how many coordinator answers the student hasn't opened yet.
// The newest answer time seen is kept per user on this device (localStorage, no personal
// data: a user id and a time).
const SEEN_EVENT = 'askdesk-escalations-seen'
const seenKey = (userId: string) => `askdesk.escalations.seen.${userId}`

export function markEscalationsSeen(userId: string, answeredAt: (string | null | undefined)[]): void {
  const newest = answeredAt.filter((x): x is string => !!x).sort().at(-1)
  if (!newest) return
  const before = localStorage.getItem(seenKey(userId))
  if (before && before >= newest) return
  localStorage.setItem(seenKey(userId), newest)
  window.dispatchEvent(new Event(SEEN_EVENT))
}

export function useUnreadAnswers(userId: string | undefined, enabled: boolean): number {
  const list = useQuery({
    queryKey: [...ESCALATIONS_KEY, 'mine'],
    queryFn: () => unwrap(api.GET('/me/escalations', { params: { query: { limit: 100 } } })),
    enabled: enabled && !!userId,
    staleTime: 60_000,
  })
  const [, rerender] = useState(0)
  useEffect(() => {
    const again = () => rerender((n) => n + 1)
    window.addEventListener(SEEN_EVENT, again)
    return () => window.removeEventListener(SEEN_EVENT, again)
  }, [])
  if (!userId || !list.data) return 0
  const seen = localStorage.getItem(seenKey(userId)) ?? ''
  return list.data.filter((e) => e.status === 'answered' && e.answered_at && e.answered_at > seen).length
}

export function useEscalationQueue(status: EscalationStatus | undefined) {
  return useQuery({
    queryKey: [...ESCALATIONS_KEY, 'queue', status ?? 'all'],
    queryFn: () => unwrap(api.GET('/escalations', { params: { query: { status, limit: 200 } } })),
  })
}

export function useEscalation(id: string) {
  return useQuery({
    queryKey: [...ESCALATIONS_KEY, 'one', id],
    queryFn: () =>
      unwrap(api.GET('/escalations/{escalation_id}', { params: { path: { escalation_id: id } } })) as Promise<StaffEscalation>,
    // 9F: the worker sends the email a moment after "Send answer"; look again every 3 s for
    // 2 minutes so "The student was emailed." appears without a reload.
    refetchInterval: (query) => (emailPending(query.state.data) ? 3000 : false),
  })
}

export function emailPending(e: StaffEscalation | undefined, now: number = Date.now()): boolean {
  if (!e || e.status !== 'answered' || e.email_sent_at || !e.answered_at) return false
  return now - new Date(e.answered_at).getTime() < 120_000
}

export function useTakeEscalation(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/escalations/{escalation_id}/take', { params: { path: { escalation_id: id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ESCALATIONS_KEY }),
  })
}

export function useAnswerEscalation(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (answer: string) =>
      unwrap(api.POST('/escalations/{escalation_id}/answer', { params: { path: { escalation_id: id } }, body: { answer } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ESCALATIONS_KEY }),
  })
}

// --- verified answers and knowledge gaps (F2-F4) ------------------------------------------

export function useVerifiedList(query: { status?: VerifiedStatus; kind?: 'answer' | 'gap' }) {
  return useQuery({
    queryKey: [...VERIFIED_KEY, 'list', query.status ?? 'all', query.kind ?? 'all'],
    queryFn: () => unwrap(api.GET('/verified-answers', { params: { query: { ...query, limit: 200 } } })),
  })
}

function useVerifiedMutation<T>(call: (input: T) => Promise<VerifiedDetail>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: call,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: VERIFIED_KEY }),
  })
}

export const usePropose = () =>
  useVerifiedMutation((body: Schemas['ProposeIn']) => unwrap(api.POST('/verified-answers', { body })))

export const useEditVerified = () =>
  useVerifiedMutation(({ id, ...body }: Schemas['EditIn'] & { id: string }) =>
    unwrap(api.POST('/verified-answers/{answer_id}/revisions', { params: { path: { answer_id: id } }, body })),
  )

export const useApprove = () =>
  useVerifiedMutation((id: string) =>
    unwrap(api.POST('/verified-answers/{answer_id}/approve', { params: { path: { answer_id: id } } })),
  )

export const useReject = () =>
  useVerifiedMutation(({ id, reason }: { id: string; reason: string }) =>
    unwrap(
      api.POST('/verified-answers/{answer_id}/reject', {
        params: { path: { answer_id: id } },
        body: { reason: reason.trim() || null },
      }),
    ),
  )

export const useArchive = () =>
  useVerifiedMutation((id: string) =>
    unwrap(api.POST('/verified-answers/{answer_id}/archive', { params: { path: { answer_id: id } } })),
  )

// --- feature flags (admins) ---------------------------------------------------------------

export function useFlags(enabled: boolean) {
  return useQuery({
    queryKey: FLAGS_KEY,
    queryFn: () => unwrap(api.GET('/admin/feature-flags')),
    enabled,
  })
}

export function useSetFlag() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ key, enabled }: { key: string; enabled: boolean }) =>
      unwrap(api.PUT('/admin/feature-flags/{key}', { params: { path: { key } }, body: { enabled } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: FLAGS_KEY }),
  })
}

export function timeAgo(iso: string, now: number = Date.now()): string {
  const minutes = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000))
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 48) return `${hours} h ago`
  return `${Math.round(hours / 24)} days ago`
}

export function duration(seconds: number): string {
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`
  return `${Math.round(seconds / 86400)} days`
}

// The India day of a timestamp, written like every other date in the app: "16 Dec 2026".
export function formatDay(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata' })
}

// A timestamp in the viewer's own time zone: "16 Dec 2026, 3:05 pm".
export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}
