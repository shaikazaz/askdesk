// Past chats (D84): the server keeps them; the chat page shows one after openPastChat put it
// where the page looks for its own chat (sessionStorage, per tab and user, 9C2 ST5).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '../api/client'
import { chatStorageKey } from '../auth/session'
import { fromServer, saveChat } from './messages'

const KEY = ['conversations'] as const

export function usePastChats(q = '', limit = 30) {
  return useQuery({
    queryKey: [...KEY, q, limit],
    queryFn: () => unwrap(api.GET('/conversations', { params: { query: { q: q || undefined, limit } } })),
    retry: false,
  })
}

export function useOpenPastChat(userId: string | undefined, onOpen: () => void) {
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.GET('/conversations/{conversation_id}', { params: { path: { conversation_id: id } } })),
    onSuccess: (detail) => {
      if (!userId) return
      saveChat(userId, fromServer(detail))
      onOpen()
    },
  })
}

export function useDeletePastChat(userId: string | undefined) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE('/conversations/{conversation_id}', { params: { path: { conversation_id: id } } })),
    onSuccess: (_data, id) => {
      // the chat still open in this tab is forgotten too: its next question would be a 404
      if (userId && sessionStorage.getItem(chatStorageKey(userId))?.includes(id)) {
        sessionStorage.removeItem(chatStorageKey(userId))
      }
      return queryClient.invalidateQueries({ queryKey: KEY })
    },
  })
}
