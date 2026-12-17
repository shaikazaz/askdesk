// SPEC I4: the privacy notice, in plain English. Public (no login needed), phone-first.
// The retention periods match the server's retention jobs (apps/api/app/retention.py).
import type { ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'

// The date the owner last reviewed this notice. The line is hidden until it is set (9C P8).
export const REVIEWED_ON: string | null = null

export const RETENTION: ReadonlyArray<readonly [string, string]> = [
  ['Your questions, AskDesk’s answers and your thumbs up/down', '180 days, then deleted'],
  ['Questions you sent to a coordinator, and their answers', '180 days after they are answered; unanswered ones 360 days after the last activity'],
  ['Demo (guest) sessions and everything asked in them', '24 hours after the session ends'],
  ['Signed-in devices', '30 days after you log out or the session ends'],
  ['Email links (confirm email, reset password) and 2FA login steps', '7 days after they are used or expire'],
  ['Audit log (who published, deleted or changed what)', '365 days'],
  ['Your account (email, role, password hash, 2FA)', 'Until you delete it'],
]

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
      <div className="flex flex-col gap-2 text-base leading-relaxed text-slate-700">{children}</div>
    </section>
  )
}

export function PrivacyPage() {
  const navigate = useNavigate()
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-5 py-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/" className="inline-flex min-h-11 items-center text-2xl font-bold text-blue-900">
          AskDesk
        </Link>
        <button
          type="button"
          onClick={() => navigate(-1)}
          className="inline-flex min-h-11 min-w-11 items-center rounded-lg px-3 text-blue-800 underline"
        >
          Back
        </button>
      </div>
      <h1 className="text-2xl font-bold tracking-tight text-slate-900">Privacy: how AskDesk uses your data</h1>
      <p className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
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
          <li>Your questions and AskDesk’s answers, with the documents they cite.</li>
          <li>Your thumbs up/down and the reason you gave.</li>
          <li>Questions you send to a coordinator, and their reply.</li>
          <li>Your signed-in devices: browser and system name, first and last use. No location.</li>
          <li>An audit log of important staff and admin actions (publishing, deleting, role changes).</li>
        </ul>
        <p className="font-medium text-slate-900">
          Please don’t type personal information (phone numbers, roll numbers, addresses) into questions. AskDesk
          doesn’t need it to answer.
        </p>
        <p>
          If you do, AskDesk hides phone numbers, email addresses and roll numbers (for example “98******10”) before it
          saves your question or sends it to an AI service. Names and other details are not hidden.
        </p>
      </Section>

      <Section title="Why">
        <p>To answer your questions from your department’s official documents, to let a coordinator reply when AskDesk can’t, to keep your account safe, and to find and fix wrong or missing answers.</p>
      </Section>

      <Section title="How long we keep it">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-slate-300">
                <th scope="col" className="py-2 pr-3 font-semibold">Data</th>
                <th scope="col" className="py-2 font-semibold">Kept for</th>
              </tr>
            </thead>
            <tbody>
              {RETENTION.map(([what, how]) => (
                <tr key={what} className="border-b border-slate-200 align-top">
                  <td className="py-2 pr-3">{what}</td>
                  <td className="py-2">{how}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>Verified answers written by staff stay as long as they are useful; they don’t contain who asked.</p>
      </Section>

      <Section title="Who can see it">
        <ul className="list-disc pl-6">
          <li>You see your own questions, answers and escalations.</li>
          <li>Coordinators (staff) see questions sent to them, thumbs-down feedback, and questions AskDesk couldn’t answer (to fix the documents).</li>
          <li>The thumbs-down list and the list of unanswered questions show no names or emails.</li>
          <li>For a question you send to a coordinator, only the coordinator who takes it sees your email (to reply to you).</li>
          <li>Admins also see the audit log and the user list.</li>
          <li>Nobody at AskDesk sells or shares your data for advertising.</li>
        </ul>
      </Section>

      <Section title="Outside services">
        <ul className="list-disc pl-6">
          <li>Groq (AI service): gets your question and short excerpts of the documents, to write the answer. For a follow-up question it also gets your last few questions and answers in this chat (with phone numbers, emails and roll numbers hidden). Not your email or name.</li>
          <li>Gemini (Google’s AI service): only for the public demo with made-up documents, never for your college’s data. Questions typed in the demo are sent to Google Gemini’s free tier, and Google may use them to improve its products, so never type real personal data in the demo.</li>
          <li>Gmail: sends AskDesk’s emails (confirm email, reset password, new-login alerts, coordinator replies) to your address.</li>
        </ul>
      </Section>

      <Section title="Delete your data">
        <p>
          Log in, open <strong>Security</strong>, and choose <strong>Delete my data</strong>. Your questions, answers,
          feedback, escalations, devices and account are deleted at once, and you get a confirmation email. Documents and
          answers you wrote as staff stay, shown as written by “Deleted user”.
        </p>
      </Section>

      <Section title="Contact">
        <p>Questions about your data: ask your department’s AskDesk coordinator or admin.</p>
      </Section>
    </main>
  )
}
