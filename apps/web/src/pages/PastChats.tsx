// Your own past chats (D84): find one, open it and go on asking, or delete it.
import { Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { type Schemas, errorMessage } from '../api/client'
import { useMe } from '../auth/session'
import { useDeletePastChat, useOpenPastChat, usePastChats } from '../chat/pastChats'
import { Alert, Button, ConfirmDialog, PageHeading, SearchField, SkeletonRows } from '../components/ui'
import { formatWhen } from '../trust/api'

export function PastChatsPage() {
  const { data: me } = useMe()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [limit, setLimit] = useState(30)
  const chats = usePastChats(q, limit)
  const open = useOpenPastChat(me?.id, () => navigate('/chat'))
  const remove = useDeletePastChat(me?.id)
  const [pending, setPending] = useState<Schemas['ConversationOut'] | null>(null)

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading>Past chats</PageHeading>
      <p className="mb-4 text-ink-600">Only you can see these. Documents may have changed since: ask again for today&apos;s answer.</p>
      <div className="mb-4">
        <SearchField label="Search your questions" onSearch={setQ} />
      </div>
      {open.isError && <Alert>{errorMessage(open.error)}</Alert>}
      {remove.isError && <Alert>{errorMessage(remove.error)}</Alert>}
      {chats.isPending && <SkeletonRows label="Loading your chats" />}
      {chats.isError && <Alert>{errorMessage(chats.error)}</Alert>}
      {chats.data?.length === 0 && (
        <p className="rounded-lg border border-dashed border-ink-300 p-6 text-center text-ink-600">
          {q ? 'No chat starts with these words.' : 'No chats yet. Your questions will be listed here.'}
        </p>
      )}
      <ul className="flex flex-col gap-2">
        {chats.data?.map((chat) => (
          <li key={chat.id} className="flex items-stretch gap-1 rounded-lg border border-ink-200 bg-white">
            <button
              type="button"
              disabled={open.isPending}
              onClick={() => open.mutate(chat.id)}
              className="break-anywhere flex min-h-11 min-w-0 flex-1 flex-col gap-1 rounded-lg p-3 text-left hover:bg-seal-50 focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              <span className="text-base text-ink-900">{chat.title}</span>
              <span className="text-sm text-ink-600">
                {formatWhen(chat.updated_at)}, {chat.questions} {chat.questions === 1 ? 'question' : 'questions'}
              </span>
            </button>
            <Button variant="ghost" className="shrink-0 px-3" aria-label={`Delete the chat "${chat.title}"`} onClick={() => setPending(chat)}>
              <Trash2 aria-hidden="true" size={16} strokeWidth={1.75} />
            </Button>
          </li>
        ))}
      </ul>
      {chats.data?.length === limit && limit < 100 && (
        <Button variant="secondary" className="mt-3" busy={chats.isFetching} onClick={() => setLimit(100)}>
          Show more
        </Button>
      )}
      {pending && (
        <ConfirmDialog
          title="Delete this chat?"
          message={<p>Its questions and answers are deleted for good. Questions you sent to a coordinator stay.</p>}
          confirmLabel="Delete"
          danger
          busy={remove.isPending}
          onConfirm={() => remove.mutate(pending.id, { onSettled: () => setPending(null) })}
          onCancel={() => setPending(null)}
        />
      )}
    </div>
  )
}
