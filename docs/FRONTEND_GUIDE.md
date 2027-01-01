# Frontend guide

React 19, TypeScript and Vite, in `frontend/`. The code is grouped by feature: everything about the
chat is in `src/chat/`, everything about documents in `src/documents/`.

## How the app starts

1. `index.html` loads `src/main.tsx`.
2. `main.tsx` puts `<App />` inside React Router's `BrowserRouter`.
3. `App.tsx` adds the error boundary and TanStack Query, then lists every route in `AppRoutes`.
4. `useMe()` asks `GET /me` who is logged in. `RequireAuth` in `components/AppShell.tsx` sends
   everybody else to the login page.

Staff pages, Account and Privacy are loaded with `lazy()`, only when they are opened. That is for
speed. The API checks the role on every request.

## Routes

| Address | Page | Who |
|---|---|---|
| `/`, `/w/:slug/login` | `LoginPage` in `pages/auth.tsx` | everyone |
| `/w/:slug/signup`, `/w/:slug/forgot-password`, `/verify-email`, `/reset-password` | `pages/auth.tsx` | everyone |
| `/demo` | `DemoPage` in `pages/auth.tsx` | everyone |
| `/privacy` | `pages/Privacy.tsx` | everyone |
| `/chat` | `pages/Chat.tsx` | logged in or demo guest |
| `/past-chats` | `pages/PastChats.tsx` | logged in or demo guest |
| `/documents` | `StudentDocuments` in `pages/Documents.tsx`; staff get `pages/StaffDocuments.tsx` | logged in or demo guest |
| `/documents/:documentId` | `DocumentPage` in `pages/Documents.tsx` | logged in or demo guest |
| `/documents/:documentId/manage` | `pages/DocumentDetail.tsx` | staff |
| `/answer-check` | `pages/AnswerCheck.tsx` | staff |
| `/account` | `pages/Account.tsx` | logged in or demo guest |
| `/setup-2fa` | `SetupTwoFactorPage` in `pages/Account.tsx` | people with an account |

## Where to find things

| I want to change ... | File |
|---|---|
| the routes | `src/App.tsx` |
| the menu and page frame | `src/components/AppShell.tsx` |
| buttons, fields, dialogs, spinners | `src/components/ui.tsx` |
| colours, fonts, text sizes | `src/index.css` (`@theme`); the rules are in [DESIGN.md](../DESIGN.md) |
| the question box | `src/chat/Composer.tsx` |
| one answer and its sources | `src/chat/AnswerCard.tsx`, `AnswerMarkdown.tsx`, `SourceViewer.tsx` |
| asking, stopping, trying again | `src/chat/useChat.ts` |
| the upload window | `src/documents/UploadDialog.tsx` |
| document requests | `src/documents/api.ts` |
| login state and logout | `src/auth/session.ts` |
| "enter your password again" | `src/auth/Reauth.tsx` |

## How the frontend talks to the backend

The browser only calls addresses that start with `/api`. In development Vite forwards them
(`proxy.ts`); in production Caddy does.

| File | Job |
|---|---|
| `src/api/schema.d.ts` | types generated from `backend/openapi.json`; never edit it by hand |
| `src/api/client.ts` | the typed client `api`, plus `unwrap()` and `ApiError` |
| `src/api/http.ts` | the one `fetch`: CSRF header, one shared token refresh, password check again |

A normal request looks like this:

```ts
const me = await unwrap(api.GET('/me'))
```

After a change of the API, make the types again:

```sh
docker compose exec api python -m app.export_openapi
cd frontend && npm run gen:api
```

### The chat

`POST /ask` answers with a stream of events. `src/chat/ask.ts` sends the question, `src/chat/sse.ts` reads the
stream, and `src/chat/useChat.ts` updates the page.

| Event | What the page does |
|---|---|
| `meta` | stores the chat id and shows how many questions are left |
| `token` | shows a preview of the answer |
| `citation` | adds a source |
| `done` | replaces the preview with the checked answer |
| `error` | shows the reason and "Try again" |

The preview may be longer than the final answer: the server removes sentences without support.

## State

- **Server data:** TanStack Query, in memory only.
- **The open chat:** `useChat`, kept for this browser tab by `src/chat/messages.ts`.
- **Login:** httpOnly cookies. JavaScript never sees a token.

There is no Redux and no other global store.

## How to add a page

1. Write the component in `src/pages/`.
2. Add a `<Route>` in `src/App.tsx`, inside the right `RequireAuth` block.
3. Add it to `MENU` in `src/components/AppShell.tsx` if it needs a menu entry, and a title in
   `src/components/pageTitle.ts`.
4. Use the parts of `src/components/ui.tsx`, so that touch size and focus stay right.
5. Write a test beside it (`src/pages/MyPage.test.tsx`). `src/test/render.tsx` helps.

## Tests

| Command, in `frontend/` | What |
|---|---|
| `npm test` | unit tests (Vitest) |
| `npm run typecheck` | TypeScript |
| `npm run build` | production build |

Browser tests are in `e2e/` and run in Docker: see [LOCAL_SETUP.md](LOCAL_SETUP.md#browser-tests).
`src/design-gate.test.ts` checks the design rules and the words shown to students, also in the README.
