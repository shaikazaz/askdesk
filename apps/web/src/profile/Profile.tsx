// 9E E1: the student's branch, year and level. Asked once in the chat with two taps (branch,
// then year; Skip is always there), shown afterwards as one line with "Change", and editable
// on the Security page. Guests can set it for their demo session. Never required.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { type Me, api, errorMessage, unwrap } from '../api/client'
import { ME_KEY } from '../auth/session'
import { Alert, Button, SelectField } from '../components/ui'

type Profile = NonNullable<Me['profile']>
type ProfileChange = { programme?: string | null; year?: number | null; level?: string | null }

export function ordinal(year: number): string {
  return ({ 1: '1st', 2: '2nd', 3: '3rd' } as Record<number, string>)[year] ?? `${year}th`
}

export function profileLabel(p: Profile | undefined): string {
  if (!p) return ''
  return [p.programme, p.level, p.year ? `${ordinal(p.year)} year` : null].filter(Boolean).join(', ')
}

export function useUpdateProfile() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProfileChange) => unwrap(api.PATCH('/me/profile', { body })),
    onSuccess: (me) => queryClient.setQueryData(ME_KEY, me),
  })
}

const CHIP =
  'min-h-11 rounded-lg border border-ink-300 bg-white px-4 text-sm font-medium text-ink-800 transition-colors hover:bg-ink-100 focus-visible:outline-2 focus-visible:outline-seal-700'

// The two-tap question, or the one line with "Change", above the chat.
export function ProfileBar({ me }: { me: Me }) {
  const options = me.workspace.profile_options
  const profile = me.profile
  const [editing, setEditing] = useState(false)
  if (!options || options.programmes.length === 0 || !profile) return null
  if (profile.asked && !editing) {
    const label = profileLabel(profile)
    return (
      <p className="flex flex-wrap items-center gap-x-2 text-sm text-ink-600">
        {label ? <span>Your branch: {label}</span> : <span>No branch set</span>}
        <Button variant="ghost" className="px-2 text-sm" onClick={() => setEditing(true)}>
          {label ? 'Change' : 'Set your branch'}
        </Button>
      </p>
    )
  }
  return <TwoTaps me={me} onDone={() => setEditing(false)} />
}

function TwoTaps({ me, onDone }: { me: Me; onDone: () => void }) {
  const options = me.workspace.profile_options!
  const update = useUpdateProfile()
  const [programme, setProgramme] = useState<string | null>(null)
  const save = (body: ProfileChange) => update.mutate(body, { onSuccess: onDone })
  return (
    <section aria-labelledby="profile-ask" className="flex flex-col gap-2 rounded-lg border border-ink-300 bg-white p-3">
      <h2 id="profile-ask" className="text-base font-medium text-ink-900">
        {programme ? `${programme}: which year?` : 'Which branch are you in?'}
      </h2>
      <p className="text-sm text-ink-600">
        Some circulars are only for one branch or year; AskDesk puts yours first.
      </p>
      <div role="group" aria-label={programme ? 'Year' : 'Branch'} className="flex flex-wrap gap-2">
        {programme
          ? options.years.map((y) => (
              <button key={y} type="button" className={CHIP} disabled={update.isPending} onClick={() => save({ programme, year: y })}>
                {ordinal(y)} year
              </button>
            ))
          : options.programmes.map((p) => (
              <button key={p} type="button" className={CHIP} onClick={() => setProgramme(p)}>
                {p}
              </button>
            ))}
      </div>
      <div>
        <Button
          variant="ghost"
          className="px-2 text-sm"
          disabled={update.isPending}
          onClick={() => save(programme ? { programme } : {})}
        >
          {programme ? 'Skip the year' : 'Skip'}
        </Button>
      </div>
      {update.isError && <Alert>{errorMessage(update.error)}</Alert>}
    </section>
  )
}

// The account page: all three fields, each can be cleared.
export function ProfileEditor({ me }: { me: Me }) {
  const options = me.workspace.profile_options
  const update = useUpdateProfile()
  const [programme, setProgramme] = useState(me.profile?.programme ?? '')
  const [year, setYear] = useState(me.profile?.year ? String(me.profile.year) : '')
  const [level, setLevel] = useState(me.profile?.level ?? '')
  if (!options || options.programmes.length === 0) return null
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        update.mutate({ programme: programme || null, year: year ? Number(year) : null, level: level || null })
      }}
    >
      <SelectField label="Branch" value={programme} onChange={(e) => setProgramme(e.target.value)}>
        <option value="">Not set</option>
        {options.programmes.map((p) => (
          <option key={p} value={p}>
            {p}
          </option>
        ))}
      </SelectField>
      <SelectField label="Year" value={year} onChange={(e) => setYear(e.target.value)}>
        <option value="">Not set</option>
        {options.years.map((y) => (
          <option key={y} value={y}>
            {ordinal(y)} year
          </option>
        ))}
      </SelectField>
      <SelectField label="Level" value={level} onChange={(e) => setLevel(e.target.value)}>
        <option value="">Not set</option>
        {options.levels.map((l) => (
          <option key={l} value={l}>
            {l}
          </option>
        ))}
      </SelectField>
      {update.isError && <Alert>{errorMessage(update.error)}</Alert>}
      {update.isSuccess && <Alert kind="success">Saved.</Alert>}
      <Button type="submit" className="self-start" busy={update.isPending}>
        Save
      </Button>
    </form>
  )
}
