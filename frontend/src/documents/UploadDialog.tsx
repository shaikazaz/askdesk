// Upload a new document, or a new version of one (SPEC B1, B5). Phone friendly: the file
// picker opens the phone's Files app; everything else is optional except the file.
import { type FormEvent, useState } from 'react'
import { useNavigate } from 'react-router'
import { errorMessage } from '../api/client'
import { Alert, Button, Dialog, SelectField, TextField } from '../components/ui'
import { type AppliesTo, AppliesToPicker, EVERYONE } from './AppliesTo'
import { MAX_UPLOAD_MB, uploadProblem, useUpload } from './api'

const ACCEPT = '.pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document'

export function UploadDialog({
  versionOf,
  onClose,
}: {
  versionOf?: { id: string; title: string; version: number }
  onClose: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [docDate, setDocDate] = useState('')
  const [visibility, setVisibility] = useState<'' | 'everyone' | 'staff'>(versionOf ? '' : 'everyone')
  const [appliesTo, setAppliesTo] = useState<AppliesTo>(EVERYONE)
  const [problem, setProblem] = useState<string | null>(null)
  const upload = useUpload()
  const navigate = useNavigate()

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const issue = uploadProblem(file)
    setProblem(issue)
    if (issue || !file) return
    upload.mutate(
      {
        file,
        title,
        docDate: docDate || undefined,
        visibility: visibility || undefined,
        versionOf: versionOf?.id,
        appliesTo: versionOf ? undefined : appliesTo, // a new version keeps the old one's
      },
      {
        onSuccess: (doc) => {
          onClose()
          navigate(`/documents/${doc.id}/manage`)
        },
      },
    )
  }

  return (
    <Dialog title={versionOf ? `New version of “${versionOf.title}”` : 'Upload a document'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3">
        {versionOf && (
          <p className="text-sm text-ink-600">
            This becomes a new version. The published version stays live until you publish the new one; title and
            visibility start from the published version.
          </p>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor="upload-file" className="text-sm font-medium text-ink-700">
            File (PDF or Word .docx, up to {MAX_UPLOAD_MB} MB)
          </label>
          <input
            id="upload-file"
            type="file"
            accept={ACCEPT}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="min-h-11 w-full rounded-lg border border-ink-500 bg-white p-2 text-base file:mr-3 file:min-h-9 file:rounded file:border-0 file:bg-seal-100 file:px-3 file:text-seal-900"
          />
        </div>
        <TextField
          label="Title"
          placeholder={versionOf ? 'Same as before' : 'From the file name'}
          maxLength={300}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <TextField
          label="Document date"
          type="date"
          hint="The date printed on the document. Needed to publish."
          value={docDate}
          onChange={(e) => setDocDate(e.target.value)}
        />
        <SelectField label="Who can see it" value={visibility} onChange={(e) => setVisibility(e.target.value as typeof visibility)}>
          {versionOf && <option value="">Same as before</option>}
          <option value="everyone">Everyone (students and staff)</option>
          <option value="staff">Staff only</option>
        </SelectField>
        {!versionOf && <AppliesToPicker value={appliesTo} onChange={setAppliesTo} />}
        {problem && <Alert>{problem}</Alert>}
        {upload.isError && <Alert>{errorMessage(upload.error)}</Alert>}
        <div className="mt-2 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={upload.isPending}>
            Upload
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
