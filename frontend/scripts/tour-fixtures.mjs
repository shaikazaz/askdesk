// Fictional data for screenshots: every /api call of the web app answered from here.
// No real documents, people or accounts (AskDesk Demo College is made up).
const T = (d) => `${d}T10:30:00Z`
const id = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`

export const OPTIONS = { programmes: ['CSE', 'ECE', 'EEE', 'ME', 'Civil'], years: [1, 2, 3, 4], levels: ['UG'] }
export const WORKSPACE = { slug: 'demo', name: 'AskDesk Demo College', is_demo: false, example_questions: ['When should I reach the exam hall?', 'When do Even Semester classes start?'], profile_options: OPTIONS }
export const ME = { id: id(1), email: 'coordinator.a@demo-college.example', role: 'admin', is_guest: false, workspace: WORKSPACE, guest_expires_at: null, two_factor_enabled: true, two_factor_setup_required: false }

const doc = (n, title, file, status, date, extra = {}) => ({
  id: id(100 + n), version_group_id: id(200 + n), version: 1, title, original_filename: file,
  mime_type: 'application/pdf', size_bytes: 184_000 + n * 9_000, page_count: 2, status, visibility: 'everyone',
  doc_date: date, failure_reason: null, personal_data: null, personal_data_confirmed_at: null,
  created_at: T(date), published_at: status === 'published' ? T(date) : null, chunk_count: 9,
  applies_to: { programmes: [], years: [], levels: [] }, ...extra,
})
export const DOCUMENTS = [
  doc(1, 'Academic Calendar 2026-27 (Revised)', 'academic-calendar-2026-27-revised.pdf', 'published', '2026-11-20', { version: 2 }),
  doc(2, 'Circular 16: Corrigendum to the List of Holidays 2027', 'circular-16-holidays-corrigendum.pdf', 'draft', '2026-12-15', {
    personal_data: { counts: { phone: 1 }, samples: ['98XXXXXX10'] },
  }),
  doc(3, 'Examination Rules 2026 (Revised)', 'exam-rules-2026-revised.pdf', 'published', '2026-06-15', { version: 2 }),
  doc(4, 'Fee Payment FAQ 2026-27', 'fee-payment-faq.pdf', 'published', '2026-07-01'),
  doc(5, 'Laboratory End Examinations - B.Tech ECE', 'ece-lab-exams-2026.pdf', 'published', '2026-12-10', {
    applies_to: { programmes: ['ECE'], years: [], levels: [] },
  }),
  doc(8, 'Hostel Rules (Staff copy)', 'hostel-rules-staff.pdf', 'published', '2026-05-12', { visibility: 'staff' }),
  doc(6, 'Library Rules', 'library-rules.pdf', 'processing', '2026-12-16', { chunk_count: null }),
  doc(7, 'Examination Rules 2026', 'exam-rules-2026.pdf', 'replaced', '2026-01-10'),
]
export const CHUNKS = [
  { chunk_index: 0, page: 1, section: '1. Holidays changed', token_count: 64, content: 'The holiday for Deepavali is moved from 28.10.2027 (Thursday) to 29.10.2027 (Friday). All other holidays stay as listed in Circular 09.', embed_text: '', has_embedding: true, is_ocr: false },
  { chunk_index: 1, page: 1, section: '2. Contact', token_count: 31, content: 'For questions contact the Registrar office, extension 2214 or 98XXXXXX10.', embed_text: '', has_embedding: true, is_ocr: false },
]
const tried = [{ chunk_id: id(301), document_id: id(103), title: 'Examination Rules 2026 (Revised)', doc_date: '2026-06-15', page: 1, section: '1. Reporting time' }]
export const ESCALATIONS = [
  { id: id(401), question: 'Can I write the supplementary exam if I was detained for attendance?', note: 'My attendance is 68%.', status: 'open', answer: null, created_at: T('2026-12-16'), answered_at: null, asked_by_email: null, message_id: id(501), sources_tried: tried, taken_by_email: null, taken_at: null, answered_by_email: null, response_seconds: null, email_sent_at: null },
  { id: id(402), question: 'Is the library open during the winter break?', note: null, status: 'in_progress', answer: null, created_at: T('2026-12-15'), answered_at: null, asked_by_email: 'student@demo-college.example', message_id: null, sources_tried: [], taken_by_email: 'coordinator.a@demo-college.example', taken_at: T('2026-12-16'), answered_by_email: null, response_seconds: null, email_sent_at: null },
  { id: id(403), question: 'When is the last date to pay the hostel fee?', note: null, status: 'answered', answer: 'The hostel fee is due on 31 January 2027 (Fee Payment FAQ 2026-27, page 2).', created_at: T('2026-12-10'), answered_at: T('2026-12-11'), asked_by_email: null, message_id: id(503), sources_tried: tried, taken_by_email: 'coordinator.a@demo-college.example', taken_at: T('2026-12-10'), answered_by_email: 'coordinator.a@demo-college.example', response_seconds: 7200, email_sent_at: T('2026-12-11') },
]
export const MY_ESCALATIONS = ESCALATIONS.map(({ id: i, question, note, status, answer, created_at, answered_at }) => ({ id: i, question, note, status, answer, created_at, answered_at }))
export const GLOSSARY = [
  ['CGPA', 'Cumulative Grade Point Average'], ['OD', 'On-duty leave'], ['ML', 'Medical leave'], ['Condonation', 'Permission to write exams with attendance between 65% and 75%, for a fee'], ['Hall ticket', 'Admit card for the exam'],
].map(([term, expansion], i) => ({ id: id(600 + i), term, expansion, updated_at: T('2026-12-01') }))
export const INSIGHTS = {
  days: 7, since: T('2026-12-10'), questions: 214, answers: 214, not_found: 19, thumbs_up: 41, thumbs_down: 9,
  helpful_rate: 82.0, escalations: 7, escalation_rate: 3.3, median_response_seconds: 5400, escalations_answered: 5,
  median_answer_ms: 2300,
  knowledge_gaps: [{ question: 'Is there a bus on Saturdays?', count: 6, not_found: 6, thumbs_down: 1, examples: ['Is there a bus on Saturdays?', 'saturday college bus timing'] }],
  thumbs_down_list: [{ message_id: id(701), question: 'What is the late fee for semester fees?', answer: 'The late fee is Rs. 500 per week [S1].', answer_type: 'answer', sources: [{ title: 'Fee Payment FAQ 2026-27', doc_date: '2026-07-01', page: 1 }], reason: 'outdated', comment: 'It changed this month', created_at: T('2026-12-14'), escalated: false }],
}
export const VERIFIED = [
  { id: id(801), group_id: id(851), revision: 1, question: 'When is the last date to pay the hostel fee?', answer: 'The hostel fee is due on 31 January 2027 [Fee Payment FAQ 2026-27, page 2].', status: 'proposed', is_knowledge_gap: false, review_reason: null, escalation_id: id(403), proposed_by_email: 'coordinator.a@demo-college.example', approved_by_email: null, approved_at: null, rejected_by_email: null, rejected_at: null, reject_reason: null, created_at: T('2026-12-11'), sources: [{ document_id: id(104), title: 'Fee Payment FAQ 2026-27', version: 1, status: 'published', doc_date: '2026-07-01', published_version_id: id(104) }], can_approve: false },
  { id: id(802), group_id: id(852), revision: 2, question: 'When should I reach the exam hall?', answer: 'Reach the examination hall 45 minutes before the exam starts.', status: 'approved', is_knowledge_gap: false, review_reason: null, escalation_id: null, proposed_by_email: 'coordinator.b@demo-college.example', approved_by_email: 'coordinator.a@demo-college.example', approved_at: T('2026-06-20'), rejected_by_email: null, rejected_at: null, reject_reason: null, created_at: T('2026-06-19'), sources: [{ document_id: id(103), title: 'Examination Rules 2026 (Revised)', version: 2, status: 'published', doc_date: '2026-06-15', published_version_id: id(103) }], can_approve: true },
  { id: id(803), group_id: id(853), revision: 1, question: 'Is the college closed on 29 October 2027?', answer: 'Yes, for Deepavali.', status: 'needs_review', is_knowledge_gap: false, review_reason: 'Circular 16 (15 Dec 2026) was published and may change this answer.', escalation_id: null, proposed_by_email: 'coordinator.b@demo-college.example', approved_by_email: 'coordinator.a@demo-college.example', approved_at: T('2026-11-02'), rejected_by_email: null, rejected_at: null, reject_reason: null, created_at: T('2026-11-01'), sources: [], can_approve: true },
]
export const USERS = [
  { id: id(1), email: 'coordinator.a@demo-college.example', role: 'admin', is_active: true, created_at: T('2026-06-01'), last_login_at: T('2026-12-17'), two_factor_enabled: true },
  { id: id(2), email: 'coordinator.b@demo-college.example', role: 'staff', is_active: true, created_at: T('2026-06-03'), last_login_at: T('2026-12-16'), two_factor_enabled: true },
  { id: id(3), email: 'student.a@demo-college.example', role: 'member', is_active: true, created_at: T('2026-08-01'), last_login_at: T('2026-12-15'), two_factor_enabled: false },
]
export const DEVICES = [
  { id: id(901), browser: 'Chrome', os: 'Android', first_seen: T('2026-09-01'), last_active: T('2026-12-17'), current: true },
  { id: id(902), browser: 'Edge', os: 'Windows', first_seen: T('2026-07-11'), last_active: T('2026-12-12'), current: false },
]
export const FLAGS = [{ key: 'verified_matching', enabled: true, default: true, description: 'Serve approved verified answers before searching' }]
export const WHATS_NEW = [
  { title: 'Circular 16: Corrigendum to the List of Holidays 2027', doc_date: '2026-12-15', kind: 'Circular' },
  { title: 'Academic Calendar 2026-27 (Revised)', doc_date: '2026-07-20', kind: 'Calendar' },
]

// [method, path regex, body] ; first match wins
export const ME_NO_2FA = { ...ME, two_factor_enabled: false, two_factor_setup_required: true }
// A made-up pattern in the shape of a QR code (not a real secret, not scannable to anything)
const cells = Array.from({ length: 21 * 21 }, (_, i) => ((i * 7919) % 11 < 5 ? 1 : 0))
const rects = cells.map((on, i) => (on ? `<rect x="${i % 21}" y="${Math.floor(i / 21)}" width="1" height="1"/>` : '')).join('')
export const QR = `data:image/svg+xml;utf8,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 25 25"><rect x="-2" y="-2" width="25" height="25" fill="#fff"/>${rects}</svg>`)}`

export const ROUTES = [
  ['POST', /^\/me\/2fa\/setup$/, { qr_svg: QR, secret: 'DEMOKEYDEMOKEYDEMOKEYDEMO' }],
  ['GET', /^\/admin\/workspace$/, { name: 'AskDesk Demo College', ...OPTIONS }],
  ['GET', /^\/me$/, ME],
  ['POST', /^\/auth\/refresh$/, ME],
  ['GET', /^\/documents$/, DOCUMENTS],
  ['GET', /^\/documents\/[^/]+\/chunks$/, CHUNKS],
  ['GET', /^\/documents\/[^/]+$/, DOCUMENTS[1]],
  ['GET', /^\/escalations$/, ESCALATIONS],
  ['GET', /^\/escalations\/[^/]+$/, ESCALATIONS[0]],
  ['GET', /^\/me\/escalations$/, MY_ESCALATIONS],
  ['GET', /^\/glossary$/, GLOSSARY],
  ['GET', /^\/insights$/, INSIGHTS],
  ['GET', /^\/reviews$/, [{ id: id(951), created_at: T('2026-12-14'), days: 7, count: 20 }]],
  ['GET', /^\/verified-answers$/, VERIFIED],
  ['GET', /^\/admin\/users$/, USERS],
  ['GET', /^\/admin\/feature-flags$/, FLAGS],
  ['GET', /^\/me\/sessions$/, DEVICES],
  ['GET', /^\/me\/2fa$/, { enabled: true, required: true, backup_codes_left: 8 }],
  ['GET', /^\/whats-new$/, WHATS_NEW],
  ['GET', /^\/w\/[^/]+\/public$/, { slug: 'demo', name: 'AskDesk Demo College', email_domain: 'demo-college.example', signup_open: true }],
  ['GET', /^\/health$/, { status: 'ok' }],
]
