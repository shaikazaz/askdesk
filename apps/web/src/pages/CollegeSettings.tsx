// 9E E1: the admin's college settings: the display name (the link's short code never changes)
// and the branch / year / level lists students choose from and documents are tagged with.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorMessage, unwrap } from '../api/client'
import { ME_KEY } from '../auth/session'
import { Alert, Button, PageHeading, SkeletonRows, TextField } from '../components/ui'

const KEY = ['admin-workspace'] as const
const LEVELS = ['UG', 'PG'] as const

const splitList = (text: string) =>
  text
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean)

export function CollegeSettingsPage() {
  const settings = useQuery({ queryKey: KEY, queryFn: () => unwrap(api.GET('/admin/workspace')) })
  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-4">
      <PageHeading>College settings</PageHeading>
      {settings.isPending && <SkeletonRows label="Loading the settings" rows={2} />}
      {settings.isError && <Alert>{errorMessage(settings.error)}</Alert>}
      {settings.data && <SettingsForm initial={settings.data} />}
    </div>
  )
}

type Settings = { name: string; programmes: string[]; years: number[]; levels: string[] }

function SettingsForm({ initial }: { initial: Settings }) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(initial.name)
  const [programmes, setProgrammes] = useState(initial.programmes.join(', '))
  const [years, setYears] = useState(String(Math.max(...initial.years, 1)))
  const [levels, setLevels] = useState<string[]>(initial.levels)
  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/admin/workspace', {
          body: {
            name,
            programmes: splitList(programmes),
            years: Array.from({ length: Number(years) }, (_, i) => i + 1),
            levels,
          },
        }),
      ),
    onSuccess: (data) => {
      queryClient.setQueryData(KEY, data)
      void queryClient.invalidateQueries({ queryKey: ME_KEY, exact: true })
    },
  })
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <TextField label="College name" value={name} maxLength={200} required onChange={(e) => setName(e.target.value)} />
      <TextField
        label="Branches"
        hint="Short names, separated by commas, for example: CSE, ECE, EEE, ME, Civil"
        value={programmes}
        onChange={(e) => setProgrammes(e.target.value)}
      />
      <TextField
        label="Number of years"
        type="number"
        min={1}
        max={6}
        value={years}
        onChange={(e) => setYears(e.target.value)}
      />
      <fieldset className="flex flex-col gap-1">
        <legend className="text-sm font-medium text-ink-700">Levels</legend>
        <div className="flex gap-4">
          {LEVELS.map((level) => (
            <label key={level} className="flex min-h-11 items-center gap-2">
              <input
                type="checkbox"
                className="size-5"
                checked={levels.includes(level)}
                onChange={(e) =>
                  setLevels(e.target.checked ? LEVELS.filter((l) => l === level || levels.includes(l)) : levels.filter((l) => l !== level))
                }
              />
              {level}
            </label>
          ))}
        </div>
      </fieldset>
      {save.isError && <Alert>{errorMessage(save.error)}</Alert>}
      {save.isSuccess && <Alert kind="success">Saved.</Alert>}
      <Button type="submit" className="self-start" busy={save.isPending} disabled={levels.length === 0}>
        Save
      </Button>
    </form>
  )
}
