// 9E E1: who a document is for. Nothing ticked = everyone (the default). Search never hides a
// document because of this; it only puts a student's own branch first and says who a rule is
// for ("Source 1 is for ECE students").
import { useMe } from '../auth/session'

const ordinal = (year: number): string =>
  ({ 1: '1st', 2: '2nd', 3: '3rd' } as Record<number, string>)[year] ?? `${year}th`

export type AppliesTo = { programmes: string[]; years: number[]; levels: string[] }
export const EVERYONE: AppliesTo = { programmes: [], years: [], levels: [] }

export function appliesLabel(a: AppliesTo | undefined | null): string {
  if (!a || (!a.programmes.length && !a.years.length && !a.levels.length)) return 'Everyone'
  const parts = []
  if (a.programmes.length) parts.push(a.programmes.join(' and '))
  if (a.levels.length) parts.push(a.levels.join(' and '))
  if (a.years.length) parts.push(`${a.years.map(ordinal).join(' and ')} year`)
  return parts.join(', ')
}

function toggle<T>(list: T[], item: T, on: boolean): T[] {
  return on ? [...list.filter((x) => x !== item), item] : list.filter((x) => x !== item)
}

export function AppliesToPicker({ value, onChange }: { value: AppliesTo; onChange: (v: AppliesTo) => void }) {
  const { data: me } = useMe()
  const options = me?.workspace.profile_options
  if (!options || options.programmes.length === 0) return null
  const box = 'flex min-h-11 items-center gap-2 text-base text-ink-800'
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="text-sm font-medium text-ink-700">Applies to</legend>
      <p className="text-sm text-ink-600">Leave everything empty if it is for everyone.</p>
      <div role="group" aria-label="Branches" className="flex flex-wrap gap-x-4">
        {options.programmes.map((p) => (
          <label key={p} className={box}>
            <input
              type="checkbox"
              className="size-5"
              checked={value.programmes.includes(p)}
              onChange={(e) =>
                onChange({ ...value, programmes: options.programmes.filter((x) => (x === p ? e.target.checked : value.programmes.includes(x))) })
              }
            />
            {p}
          </label>
        ))}
      </div>
      <div role="group" aria-label="Years" className="flex flex-wrap gap-x-4">
        {options.years.map((y) => (
          <label key={y} className={box}>
            <input
              type="checkbox"
              className="size-5"
              checked={value.years.includes(y)}
              onChange={(e) => onChange({ ...value, years: toggle(value.years, y, e.target.checked).sort() })}
            />
            {ordinal(y)} year
          </label>
        ))}
      </div>
    </fieldset>
  )
}
