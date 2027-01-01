// Small shared UI pieces. Phone first (SPEC K2): every control is at least 44 px tall
// (min-h-11) and inputs use a 16 px font so phones don't zoom in when they get focus.
import {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'
import { Check } from 'lucide-react'

type Variant = 'primary' | 'secondary' | 'danger' | 'ghost'

// 9D (DESIGN.md): one accent button, paper-and-ink secondaries, quiet colour changes only.
export const VARIANTS: Record<Variant, string> = {
  primary: 'bg-seal-800 text-white hover:bg-seal-900 active:bg-seal-950 disabled:bg-seal-300',
  secondary:
    'border border-ink-500 bg-white text-ink-900 hover:bg-ink-100 active:bg-ink-200 disabled:border-ink-300 disabled:text-ink-500',
  danger: 'bg-danger-700 text-white hover:bg-danger-800 active:bg-danger-800 disabled:bg-danger-300',
  ghost: 'text-seal-800 hover:bg-seal-50 active:bg-seal-100 disabled:text-ink-500',
}

export const BUTTON_BASE =
  'inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg px-4 text-base font-medium ' +
  'transition-[color,background-color,border-color,transform] duration-150 active:scale-[0.98] motion-reduce:active:scale-100 ' +
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-seal-700 disabled:cursor-not-allowed'

export function Button({
  variant = 'primary',
  className = '',
  busy = false,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; busy?: boolean }) {
  return (
    <button
      type="button"
      {...props}
      disabled={props.disabled || busy}
      aria-busy={busy || undefined}
      className={`${BUTTON_BASE} ${VARIANTS[variant]} ${className}`}
    >
      {busy && <Spinner />}
      {children}
    </button>
  )
}

// 9D: loading lists show the shape of what is coming (static grey rows), not a spinner.
export function SkeletonRows({ label, rows = 3 }: { label: string; rows?: number }) {
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-2">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} aria-hidden="true" className="h-16 rounded-lg border border-ink-200 bg-ink-100" />
      ))}
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span
      role={label ? 'status' : undefined}
      aria-label={label}
      className="inline-block size-4 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none"
    />
  )
}

// The field edge is ink-500 (more than 3:1 on paper), the focus ring the accent.
const INPUT =
  'min-h-11 w-full rounded-lg border border-ink-500 bg-white px-3 text-base text-ink-900 ' +
  'placeholder:text-ink-500 focus:border-seal-700 focus:outline-2 focus:outline-offset-1 focus:outline-seal-700'

export function TextField({
  label,
  hint,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId()
  const hintId = hint ? `${id}-hint` : undefined
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-ink-700">
        {label}
      </label>
      <input id={id} aria-describedby={hintId} className={INPUT} {...props} />
      {hint && (
        <p id={hintId} className="text-sm text-ink-500">
          {hint}
        </p>
      )}
    </div>
  )
}

export function TextArea({
  label,
  hint,
  max,
  value,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; hint?: string; max?: number; value: string }) {
  const id = useId()
  const tooLong = max !== undefined && value.trim().length > max
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-ink-700">
        {label}
      </label>
      <textarea
        id={id}
        rows={4}
        value={value}
        aria-describedby={`${id}-help`}
        aria-invalid={tooLong || undefined}
        className="min-h-11 w-full rounded-lg border border-ink-500 bg-white px-3 py-2 text-base text-ink-900 focus:border-seal-700 focus:outline-2 focus:outline-seal-700"
        {...props}
      />
      <p id={`${id}-help`} className="flex justify-between gap-2 text-sm text-ink-500">
        <span>{hint}</span>
        {max !== undefined && (
          <span className={tooLong ? 'font-semibold text-danger-700' : undefined}>
            {value.trim().length}/{max}
          </span>
        )}
      </p>
    </div>
  )
}

// A search box that waits until typing stops, so not every letter asks the server.
export function SearchField({ label, onSearch }: { label: string; onSearch: (text: string) => void }) {
  const [text, setText] = useState('')
  const send = useRef(onSearch)
  useEffect(() => {
    send.current = onSearch
  })
  useEffect(() => {
    const timer = setTimeout(() => send.current(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])
  return <TextField label={label} type="search" value={text} maxLength={100} onChange={(e) => setText(e.target.value)} />
}

export function SelectField({
  label,
  children,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement> & { label: string; children: ReactNode }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-ink-700">
        {label}
      </label>
      <select id={id} className={INPUT} {...props}>
        {children}
      </select>
    </div>
  )
}

export function Alert({
  kind = 'error',
  children,
}: {
  kind?: 'error' | 'info' | 'success' | 'warning'
  children: ReactNode
}) {
  const styles = {
    error: 'border-danger-300 bg-danger-50 text-danger-800',
    info: 'border-ink-300 bg-white text-ink-800',
    success: 'border-ok-200 bg-ok-50 text-ok-800',
    warning: 'border-warn-300 bg-warn-50 text-warn-900',
  }[kind]
  return (
    <div
      role={kind === 'error' ? 'alert' : 'status'}
      className={`rounded-lg border p-3 text-sm ${styles} ${kind === 'success' ? 'flex animate-fade-in items-start gap-2' : ''}`}
    >
      {kind === 'success' && <Check aria-hidden="true" size={16} strokeWidth={1.75} className="mt-0.5 shrink-0" />}
      {children}
    </div>
  )
}

export function Badge({
  tone = 'slate',
  children,
}: {
  tone?: 'slate' | 'green' | 'amber' | 'red' | 'blue' | 'purple' | 'draft'
  children: ReactNode
}) {
  // 9D: a badge reads like a small rubber stamp on paper (a ruled border, the ink of its
  // meaning), not a coloured pill.
  const styles = {
    slate: 'border-ink-500 text-ink-700',
    green: 'border-ok-700 text-ok-800',
    amber: 'border-warn-700 text-warn-800',
    red: 'border-danger-700 text-danger-800',
    blue: 'border-seal-700 text-seal-800',
    purple: 'border-verified-800 text-verified-800',
    draft: 'border-dashed border-draft-700 text-draft-700', // 9G: not verified's purple
  }[tone]
  return (
    <span className={`inline-flex items-center rounded border px-2 text-sm font-medium ${styles}`}>
      {children}
    </span>
  )
}

// A modal dialog: a bottom sheet on phones, centred on bigger screens. Escape and the
// backdrop close it; focus moves into it and back to where it was on close.
// 9D WE4: Tab stays inside the dialog, the page behind is inert, and Escape closes only the
// dialog on top (the re-auth dialog over a confirm dialog).
const openDialogs: HTMLElement[] = []
const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])'
export function Dialog({
  title,
  onClose,
  children,
  onTop = false,
}: {
  title: string
  onClose: () => void
  children: ReactNode
  // Above every other dialog: the re-auth dialog opens while the page's own confirm dialog
  // (e.g. "Delete this document?") is still open, and must be the one you can click.
  onTop?: boolean
}) {
  const titleId = useId()
  const panel = useRef<HTMLDivElement>(null)
  const close = useRef(onClose)
  close.current = onClose
  // Runs once per opening: focus is not moved again while the user types inside.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    const me = panel.current
    if (!me) return
    openDialogs.push(me)
    const root = document.getElementById('root')
    root?.setAttribute('inert', '')
    me.querySelector<HTMLElement>(FOCUSABLE)?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (openDialogs[openDialogs.length - 1] !== me) return // only the top dialog
      if (event.key === 'Escape') {
        event.stopPropagation()
        close.current()
        return
      }
      if (event.key !== 'Tab') return
      const items = Array.from(me.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (!items.length) return
      const first = items[0]
      const last = items[items.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      } else if (!me.contains(document.activeElement)) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      openDialogs.splice(openDialogs.indexOf(me), 1)
      if (!openDialogs.length) root?.removeAttribute('inert')
      previous?.focus?.()
    }
  }, [])
  return createPortal(
    <div
      className={`fixed inset-0 ${onTop ? 'z-[60]' : 'z-50'} flex animate-fade-in items-end justify-center bg-ink-900/50 sm:items-center sm:p-4`}
    >
      <button type="button" aria-label="Close" tabIndex={-1} className="absolute inset-0 cursor-default" onClick={onClose} />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative max-h-[85dvh] w-full animate-rise-in overflow-y-auto rounded-t-lg border border-ink-300 bg-white p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] shadow-lg sm:max-w-lg sm:rounded-lg"
      >
        <h2 id={titleId} className="break-anywhere mb-3 text-xl text-ink-900">
          {title}
        </h2>
        {children}
      </div>
    </div>,
    document.body,
  )
}

export function ConfirmDialog({
  title,
  message,
  confirmLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  title: string
  message: ReactNode
  confirmLabel: string
  danger?: boolean
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  return (
    <Dialog title={title} onClose={onCancel}>
      <div className="text-ink-700">{message}</div>
      <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button variant={danger ? 'danger' : 'primary'} busy={busy} onClick={onConfirm}>
          {confirmLabel}
        </Button>
      </div>
    </Dialog>
  )
}

export function PageHeading({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h1 className="break-anywhere text-3xl text-ink-900">{children}</h1>
      {actions}
    </div>
  )
}
