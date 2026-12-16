// Glossary (SPEC D8): staff and admins keep the workspace's abbreviations and local words.
// A question that uses a term is also searched with its meaning ("OD" -> "on-duty").
// Phone first: one column of cards; the add form sits on top.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, Button, ConfirmDialog, PageHeading, Spinner, TextField } from '../components/ui'

type Term = Schemas['GlossaryOut']
const GLOSSARY_KEY = ['glossary'] as const

function TermForm({
  initial,
  submitLabel,
  busy,
  onSubmit,
  onCancel,
}: {
  initial?: { term: string; expansion: string }
  submitLabel: string
  busy: boolean
  onSubmit: (value: { term: string; expansion: string }) => void
  onCancel?: () => void
}) {
  const [term, setTerm] = useState(initial?.term ?? '')
  const [expansion, setExpansion] = useState(initial?.expansion ?? '')
  const ready = term.trim() !== '' && expansion.trim() !== ''
  function submit(event: FormEvent) {
    event.preventDefault()
    if (ready) onSubmit({ term: term.trim(), expansion: expansion.trim() })
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-3 sm:flex-row sm:items-end">
      <div className="sm:w-40">
        <TextField label="Term" value={term} maxLength={40} onChange={(e) => setTerm(e.target.value)} placeholder="OD" />
      </div>
      <div className="flex-1">
        <TextField
          label="Meaning"
          value={expansion}
          maxLength={200}
          onChange={(e) => setExpansion(e.target.value)}
          placeholder="on-duty"
        />
      </div>
      <div className="flex gap-2">
        {onCancel && (
          <Button variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" busy={busy} disabled={!ready}>
          {submitLabel}
        </Button>
      </div>
    </form>
  )
}

export function GlossaryPage() {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: GLOSSARY_KEY })
  const terms = useQuery({ queryKey: GLOSSARY_KEY, queryFn: () => unwrap(api.GET('/glossary')) })
  const [editing, setEditing] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Term | null>(null)
  const [formKey, setFormKey] = useState(0) // a new key empties the add form

  const add = useMutation({
    mutationFn: (body: { term: string; expansion: string }) => unwrap(api.POST('/glossary', { body })),
    onSuccess: () => {
      setFormKey((k) => k + 1)
      return refresh()
    },
  })
  const edit = useMutation({
    mutationFn: ({ id, ...body }: { id: string; term: string; expansion: string }) =>
      unwrap(api.PATCH('/glossary/{term_id}', { params: { path: { term_id: id } }, body })),
    onSuccess: () => {
      setEditing(null)
      return refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE('/glossary/{term_id}', { params: { path: { term_id: id } } })),
    onSuccess: refresh,
    onSettled: () => setDeleting(null),
  })
  const error = add.error ?? edit.error ?? remove.error

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading>Glossary</PageHeading>
      <p className="mb-4 text-slate-600">
        Short forms students use, and what they mean. When a question uses a term, AskDesk also searches with its
        meaning, for example "OD claim" also finds "on-duty claim".
      </p>

      <section aria-label="Add a term" className="mb-5 rounded-xl border border-slate-200 bg-white p-3">
        <TermForm key={formKey} submitLabel="Add" busy={add.isPending} onSubmit={(v) => add.mutate(v)} />
      </section>

      {error && <Alert>{errorMessage(error)}</Alert>}
      {terms.isPending && <Spinner label="Loading the glossary" />}
      {terms.isError && <Alert>{errorMessage(terms.error)}</Alert>}
      {terms.data?.length === 0 && <p className="text-slate-600">No terms yet. Add the first one above.</p>}

      <ul className="flex flex-col gap-2">
        {terms.data?.map((item) => (
          <li key={item.id} className="rounded-xl border border-slate-200 bg-white p-3">
            {editing === item.id ? (
              <TermForm
                initial={item}
                submitLabel="Save"
                busy={edit.isPending}
                onSubmit={(v) => edit.mutate({ id: item.id, ...v })}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                <p className="min-w-0 break-words text-slate-900">
                  <span className="font-semibold">{item.term}</span>
                  <span className="text-slate-500"> = </span>
                  {item.expansion}
                </p>
                <div className="flex gap-2">
                  <Button variant="secondary" onClick={() => setEditing(item.id)} aria-label={`Edit ${item.term}`}>
                    Edit
                  </Button>
                  <Button variant="secondary" onClick={() => setDeleting(item)} aria-label={`Delete ${item.term}`}>
                    Delete
                  </Button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>

      {deleting && (
        <ConfirmDialog
          title={`Delete "${deleting.term}"?`}
          message={<p>Questions that use it will no longer be searched with "{deleting.expansion}".</p>}
          confirmLabel="Delete"
          danger
          busy={remove.isPending}
          onConfirm={() => remove.mutate(deleting.id)}
          onCancel={() => setDeleting(null)}
        />
      )}
    </div>
  )
}
