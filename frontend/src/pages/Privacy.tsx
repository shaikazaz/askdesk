// SPEC I4: the privacy notice, in plain English. Public (no login needed), phone-first.
// The retention periods match the server's retention jobs (backend/app/retention.py).
import type { ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'

// The date the owner last reviewed this notice. The line is hidden until it is set (9C P8).
export const REVIEWED_ON: string | null = null

export const RETENTION: ReadonlyArray<readonly [string, string]> = [
  ['Your questions, AskDesk’s answers and your thumbs up/down', '180 days, then deleted'],
  ['Older questions sent to a coordinator', '180 days after they were answered; unanswered ones 360 days'],
  ['Demo (guest) sessions and everything asked in them', '24 hours after the session ends'],
  ['Signed-in devices', '30 days after you log out or the session ends'],
  ['Email links (confirm email, reset password) and 2FA login steps', '7 days after they are used or expire'],
  ['Audit log (who published, deleted or changed what)', '365 days'],
  ['Your account (email, role, password hash, 2FA)', 'Until you delete it'],
]

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-xl font-semibold text-ink-900">{title}</h2>
      <div className="flex flex-col gap-2 text-base leading-relaxed text-ink-700">{children}</div>
    </section>
  )
}

export function PrivacyPage() {
  const navigate = useNavigate()
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-5 py-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/" className="inline-flex min-h-11 items-center font-serif text-xl font-semibold text-ink-900">
          AskDesk
        </Link>
        <button
          type="button"
          onClick={() => navigate(-1)}
          className="inline-flex min-h-11 min-w-11 items-center rounded-lg px-3 text-seal-800 underline"
        >
          Back
        </button>
      </div>
      <h1 className="text-3xl text-ink-900">Privacy: how AskDesk uses your data</h1>
      <p className="rounded-lg border border-warn-300 bg-warn-50 p-3 text-sm text-warn-900">
        Plain-language notice, not legal advice.
        {REVIEWED_ON && (
          <>
            {' '}
            Last reviewed on <strong>{REVIEWED_ON}</strong>.
          </>
        )}
      </p>

      <Section title="What AskDesk stores">
        <ul className="list-disc pl-6">
          <li>Your account: college email, role, a hash of your password (never the password itself), your 2FA settings.</li>
          <li>Your questions and AskDesk’s answers, with the documents they cite. A question is saved as soon as you send it, also when its answer fails or you stop it.</li>
          <li>Your thumbs up/down and the reason you gave.</li>
          <li>Your signed-in devices: browser and system name, first and last use. No location.</li>
          <li>A log of important staff actions (publishing, deleting, role changes).</li>
          <li>In your browser: a login cookie, your college’s code, and the open chat until you close the tab or log out.</li>
        </ul>
        <p className="font-medium text-ink-900">Please don’t type personal details into questions. AskDesk doesn’t need them to answer.</p>
        <p>
          If you do, AskDesk hides phone numbers, email addresses and roll numbers that it recognises (for example
          “98******10”) before it saves your question or sends it to an AI service. Names and other details are not hidden.
        </p>
      </Section>

      <Section title="Why">
        <p>To answer your questions from your college’s official documents, to keep your account safe, and to find and fix wrong or missing answers.</p>
      </Section>

      <Section title="How long we keep it">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-ink-300">
                <th scope="col" className="py-2 pr-3 font-semibold">Data</th>
                <th scope="col" className="py-2 font-semibold">Kept for</th>
              </tr>
            </thead>
            <tbody>
              {RETENTION.map(([what, how]) => (
                <tr key={what} className="border-b border-ink-200 align-top">
                  <td className="py-2 pr-3">{what}</td>
                  <td className="py-2">{how}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>Old rows are deleted by a job that runs every night (demo sessions: every hour).</p>
      </Section>

      <Section title="Who can see it">
        <ul className="list-disc pl-6">
          <li>Your chats are shown only to you.</li>
          <li>Staff can get a list of thumbs-down answers and of questions AskDesk couldn’t answer, to fix the documents. These lists show no names or emails.</li>
          <li>Admins can also get the user list and the log of staff actions.</li>
          <li>Whoever runs the server can reach its database.</li>
        </ul>
      </Section>

      <Section title="Outside services">
        <ul className="list-disc pl-6">
          <li>Cloudflare (search service, only on the public demo): gets your question, to find the matching parts of the documents. Not your email or name.</li>
          <li>Groq (AI service): gets your question and parts of the documents, to write the answer. For a follow-up question it also gets your last few questions and answers in this chat. Not your email or name.</li>
          <li>Gemini (Google’s AI service): may be used only for the public demo with made-up documents, never for your college’s data. Google may use demo questions to improve its products.</li>
          <li>An email service (Brevo or Gmail, set by the server’s owner): sends AskDesk’s emails to your address, such as confirm email, reset password and new-login alerts.</li>
        </ul>
        <p>These services have their own privacy rules, which AskDesk doesn’t control. Searching the documents happens on AskDesk’s own server.</p>
      </Section>

      <Section title="Delete your data">
        <p>
          Log in, open <strong>Account</strong>, and choose <strong>Delete my data</strong>. Your questions, answers,
          feedback, devices and account are deleted at once, and you get a confirmation email. You can also delete one
          chat under <strong>Past chats</strong>. Documents and answers you wrote as staff stay, shown as written by
          “Deleted user”.
        </p>
      </Section>

      <Section title="Contact">
        <p>Questions about your data: ask your department office.</p>
      </Section>
    </main>
  )
}
