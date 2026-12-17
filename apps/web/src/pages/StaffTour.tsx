// 9E E4: the staff side, shown to visitors of the public demo without an account. Real screens
// of the app with fictional data, made by `npm run tour:shots` (scripts/tour-shots.mjs):
// a phone picture on small screens, a PC picture on larger ones.
import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router'

export const TOUR = [
  {
    shot: 'documents',
    title: 'Documents and versions',
    caption: 'Every circular with its status and version. A new version replaces the old one only when it is published.',
  },
  {
    shot: 'personal-data',
    title: 'Personal data check',
    caption: 'Before a document is published, AskDesk looks for phone numbers, emails and roll numbers, and a person confirms.',
  },
  {
    shot: 'approvals',
    title: 'Verified answers need two people',
    caption: 'A coordinator can write an answer for common questions; a different coordinator has to approve it.',
  },
  {
    shot: 'escalations',
    title: 'Questions for coordinators',
    caption: 'What AskDesk couldn’t answer goes to the coordinators, with the documents it already searched.',
  },
  {
    shot: 'insights',
    title: 'Insights',
    caption: 'What students ask, what was not found and which answers got a thumbs-down, without names.',
  },
  {
    shot: 'two-factor',
    title: 'Two-factor sign-in for staff',
    caption: 'Staff and admins must use an authenticator app. The QR code here is a placeholder.',
  },
  {
    shot: 'college-settings',
    title: 'Branches and years',
    caption: 'Admins list the branches and years; students pick theirs, and documents say who they are for.',
  },
] as const

export function StaffTourPage() {
  return (
    <main className="mx-auto flex w-full max-w-5xl flex-col gap-8 px-5 py-8">
      <Link to="/" className="inline-flex min-h-11 items-center self-start text-seal-800 underline">
        <ArrowLeft aria-hidden="true" size={16} strokeWidth={1.75} className="mr-1" />
        AskDesk
      </Link>
      <div className="flex flex-col gap-2">
        <h1 className="text-3xl text-ink-900">What coordinators see</h1>
        <p className="max-w-[68ch] text-base text-ink-700">
          The demo lets you ask questions as a student. These are the staff screens of the same app, with the fictional
          demo college&apos;s data.
        </p>
      </div>
      <ol className="flex flex-col gap-10">
        {TOUR.map((item, i) => (
          <li key={item.shot} className="flex flex-col gap-3 border-t border-ink-200 pt-6">
            <h2 className="text-xl text-ink-900">
              {i + 1}. {item.title}
            </h2>
            <p className="max-w-[68ch] text-base text-ink-700">{item.caption}</p>
            <picture>
              <source media="(max-width: 640px)" srcSet={`/tour/${item.shot}-phone.webp`} width={375} height={812} />
              <img
                src={`/tour/${item.shot}-pc.webp`}
                alt={`${item.title}: the staff screen`}
                width={1280}
                height={800}
                loading={i === 0 ? 'eager' : 'lazy'}
                className="h-auto w-full max-w-full rounded-lg border border-ink-300 sm:w-auto"
              />
            </picture>
          </li>
        ))}
      </ol>
    </main>
  )
}
