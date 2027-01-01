"""Random PDFs of many kinds, with questions whose answers are known (DECISIONS D81).

A fixed question list only shows that the listed questions work. This writes new documents
every time: a seed picks the kinds, names, numbers, wording and page layout (one or two
columns, ruled tables or tables without lines, boxes side by side, text inside a picture,
scans), and each fact comes with a question in other words than the document uses. A seed
nobody has looked at is an honest test.

    python -m evaluation.scripts.anypdf make --seed 11 --out /evaluation/anypdf/11   # HTML + questions
    (print the HTML to PDF with Chromium: evaluation/scripts/render.mjs)
    python -m evaluation.scripts.anypdf scan --out /evaluation/anypdf/11             # pages -> pictures

Everything is fictional. The output folder is never committed.
"""

# ruff: noqa: E501  (long lines of invented document text)

import argparse
import base64
import io
import json
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

FIRST = (
    "Asha Ravi Meera Tomas Farida Ines Kabir Leena Oskar Priya Samir Tara Viktor Yusuf Nadia Hugo"
)
LAST = "Okafor Vestergaard Iyer Bilimoria Achterberg Menon Duarte Lindqvist Rao Haddad Kowalski Sen"
PLACE = "Harrow Bay,Velmora,Sundarpur,Lake Perrin,Marlow Cross,Tarnfield,Osthaven,Pinewick,Dunmere"
STEM = "Norvale Quillon Brightfen Kestrel Halden Orbique Zentara Calder Mirova Tessel Lumora Pexton"
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
FILLER = (
    "The team reviews this section once a year and records every change.",
    "Questions about this part can be sent to the responsible office during working hours.",
    "Earlier versions of this text are kept in the archive for reference only.",
    "The figures were checked by two people before this document was released.",
    "Readers should look at the whole section, because single sentences can mislead.",
    "Nothing here replaces advice that fits a single case.",
    "The wording was agreed after several rounds of comments.",
    "Small delays may happen when an office is closed for a holiday.",
    "Copies in other languages are for convenience and do not change the meaning.",
    "Where a term is not explained, its ordinary meaning applies.",
)


@dataclass
class Question:
    kind: str  # fact, table, number, multi_part, calculation, comparison, picture, missing
    text: str
    has: list[str]  # every item must be in the answer; "a|b" = either
    page: int | None = None
    lacks: list[str] = field(default_factory=list)
    also: list[str] = field(default_factory=list)  # other titles the answer needs


@dataclass
class Doc:
    title: str
    family: str
    date: str
    pages: list[str] = field(default_factory=list)  # HTML of each page
    questions: list[Question] = field(default_factory=list)
    columns: int = 1
    scanned: bool = False

    def page(self, html: str) -> int:
        self.pages.append(html)
        return len(self.pages)

    def ask(self, kind: str, text: str, has: list[str], page: int | None = None, **kw) -> None:
        self.questions.append(Question(kind, text, has, page, **kw))


class Maker:
    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)  # noqa: S311  # test data, not security
        self._stems = STEM.split()
        self.r.shuffle(self._stems)

    def name(self) -> str:
        return f"{self.r.choice(FIRST.split())} {self.r.choice(LAST.split())}"

    def company(self, kind: str) -> str:
        return f"{self._stems.pop()} {kind}"

    def place(self) -> str:
        return self.r.choice(PLACE.split(","))

    def day(self, year: int) -> str:
        return f"{self.r.randint(1, 28)} {self.r.choice(MONTHS)} {year}"

    def fill(self, n: int) -> str:
        return " ".join(self.r.sample(FILLER, min(n, len(FILLER))))

    def para(self, *facts: str, extra: int = 2) -> str:
        """Facts in the middle of ordinary text."""
        filler = self.r.sample(FILLER, extra)
        at = self.r.randint(0, extra)
        return "<p>" + " ".join([*filler[:at], *facts, *filler[at:]]) + "</p>"

    def table(self, rows: list[list[str]], style: str | None = None, numbers: bool = True) -> str:
        style = style or self.r.choice(["ruled", "plain", "lines", "plain"])
        out = [f'<table class="{style}">']
        for i, row in enumerate(rows):
            tag = "th" if i == 0 else "td"
            cells = "".join(
                f'<{tag} class="{"n" if j and numbers else "t"}">{c}</{tag}>'
                for j, c in enumerate(row)
            )
            out.append(f"<tr>{cells}</tr>")
        return "".join([*out, "</table>"])


def money(value: float) -> str:
    return f"{value:,.2f}"


def head(r: random.Random, number: int, text: str) -> str:
    return f"<h2>{number}. {text}</h2>" if r.random() < 0.5 else f"<h2>{text}</h2>"


def picture(lines: list[tuple[str, float]], title: str) -> str:
    """A bar chart as a real picture: its words and numbers exist only as pixels."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1100, 130 + 90 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    big, normal = ImageFont.load_default(size=38), ImageFont.load_default(size=32)
    draw.text((30, 25), title, fill="black", font=big)
    top = max(v for _, v in lines)
    for i, (label, value) in enumerate(lines):
        y = 105 + i * 90
        draw.text((30, y + 8), label, fill="black", font=normal)
        width = int(520 * value / top)
        draw.rectangle((330, y, 330 + width, y + 52), fill=(90, 130, 170))
        draw.text((350 + width, y + 8), f"{value:g}", fill="black", font=normal)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = base64.b64encode(buffer.getvalue()).decode()
    return f'<img style="width:150mm" src="data:image/png;base64,{data}">'


# --- the kinds of documents -------------------------------------------------------------------


def finance(m: Maker) -> list[Doc]:
    """Two annual reports of one company: numbers with decimals, brackets for losses."""
    r, company, docs = m.r, m.company("Industries Limited"), []
    rows = ["Revenue from operations", "Other income", "Employee benefits expense"]
    rows += ["Finance costs", "Profit for the year"]
    values = {name: [r.uniform(500, 60000) for _ in range(3)] for name in rows}
    segments = {s: r.uniform(-900, 4000) for s in ("Retail", "Export", "Services")}
    style = r.choice(["plain", "lines", "plain", "ruled"])
    for i, year in enumerate((2024, 2025), start=1):
        label, before = f"{year - 1}-{year % 100}", f"{year - 2}-{(year - 1) % 100}"
        d = Doc(f"{company} Annual Report {label}", "finance", f"{year}-06-15")
        dividend, boss, plants = r.randint(5, 60) / 4, m.name(), r.randint(3, 19)
        d.page(
            f"<h1>{company}</h1><h2>Annual Report {label}</h2>"
            f"<p>For the financial year ended 31 March {year}. Amounts are in INR lakh.</p>"
            + head(r, 1, "Message to shareholders")
            + m.para(f"The Board recommends a dividend of INR {dividend:.2f} per equity share.")
            + m.para(f"We now run {plants} plants. {boss} joined the Board as Chairperson.")
            + m.para(extra=4)
        )
        table = [["Particulars", "Note", label, before]]
        table += [
            [n, str(17 + k), money(v[i]), money(v[i - 1])]
            for k, (n, v) in enumerate(values.items(), start=1)
        ]
        p = d.page(
            head(r, 2, "Statement of Profit and Loss")
            + m.table(table, style)
            + m.para(extra=3)
            + head(r, 3, "Segment results")
            + m.table(
                [["Segment", f"Result {label}"]]
                + [
                    [s, money(v * i) if v > 0 else f"({money(-v * i)})"]
                    for s, v in segments.items()
                ],
                style,
            )
        )
        pick = r.choice(rows)
        d.ask(
            "table",
            f"What was the {pick.lower()} of {company} in {label}?",
            [money(values[pick][i])],
            p,
        )
        d.ask(
            "fact",
            f"How much dividend per share does {company} propose for {label}?",
            [f"{dividend:.2f}|{dividend:g}"],
            1,
        )
        d.ask("fact", f"Who became chairperson of {company} in {label}?", [boss], 1)
        docs.append(d)
    now, old = docs[1], docs[0]
    a, b = values["Revenue from operations"][1], values["Revenue from operations"][2]
    now.ask(
        "comparison",
        f"Compare the revenue from operations of {company} in 2023-24 and 2024-25.",
        [money(a), money(b)],
        2,
        also=[old.title],
    )
    change = abs(round(b, 2) - round(a, 2))
    now.ask(
        "calculation",
        f"By how much did {company}'s revenue from operations change from 2023-24 to 2024-25?",
        [f"{change:,.2f}|{change:.2f}"],
        2,
    )
    now.ask("missing", f"What is the share price of {company} on the stock exchange today?", [])
    return docs


def contract(m: Maker) -> list[Doc]:
    """An agreement and an amendment that changes two clauses of it."""
    r = m.r
    client, supplier = m.company("Logistics Private Limited"), m.company("Software LLP")
    pay, notice, secret, cap = r.choice([15, 30, 40]), r.choice([60, 75, 90]), r.randint(2, 7), 12
    fee, uptime, breach = r.randint(20, 90) * 5000, r.choice([99.5, 98.0, 99.2]), r.randint(18, 72)
    city, start = m.place(), m.day(2025)
    d = Doc(f"Services Agreement {client}", "contract", "2025-02-01")
    d.page(
        f"<h1>Services Agreement</h1><p>This Agreement is made on {start} between {client} "
        f'("Client") and {supplier} ("Supplier").</p><h2>1. Term</h2>'
        "<p>1.1 The Agreement continues for an initial term of three (3) years.</p>"
        f"<h2>2. Fees</h2><p>2.1 The monthly fee is INR {fee:,}, exclusive of taxes.</p>"
        f"<p>2.2 The Client shall settle each valid invoice within {pay} days of receiving it.</p>"
        "<h2>3. Service levels</h2>"
        f"<p>3.1 The hosted service shall be available for {uptime} percent of each month.</p>"
        + m.para(extra=3)
    )
    p = d.page(
        "<h2>4. Confidentiality</h2>"
        f"<p>4.1 Both parties keep confidential information secret for {secret} years after the "
        "Agreement ends.</p><h2>5. Data protection</h2>"
        f"<p>5.1 The Supplier shall report a personal data breach within {breach} hours.</p>"
        "<h2>6. Liability</h2>"
        f"<p>6.1 Liability is limited to the fees paid in the {cap} months before the claim. This "
        "limit does not apply to fraud or to a breach of clause 4.</p><h2>7. Termination</h2>"
        f"<p>7.1 Either party may end this Agreement without cause with {notice} days' written "
        f"notice.</p><p>7.2 The courts of {city} have exclusive jurisdiction.</p>"
    )
    d.ask("fact", f"For how long does the {client} agreement run at first?", ["3 year|three"], 1)
    d.ask(
        "fact", f"How much warning is needed to cancel the {client} contract?", [f"{notice} day"], p
    )
    d.ask(
        "multi_part",
        f"In the {client} agreement, how fast must a data breach be reported, how long does the "
        "secrecy duty last and which city's courts decide disputes?",
        [f"{breach} hour", f"{secret} year", city],
        p,
    )
    d.ask(
        "condition",
        f"When does the liability cap in the {client} agreement not apply?",
        ["fraud", "clause 4|confidential|secre"],
        p,
    )
    d.ask("missing", f"What insurance must the supplier carry under the {client} agreement?", [])
    new_pay, new_fee = pay + r.choice([5, 10, 15]), fee + r.randint(2, 9) * 5000
    a = Doc(f"Amendment No. 1 to the Services Agreement {client}", "contract", "2025-11-10")
    a.page(
        f"<h1>Amendment No. 1</h1><p>Dated 10 November 2025, between {client} and {supplier}. The "
        f"parties change the Services Agreement of {start} from 1 December 2025.</p>"
        f'<h2>1. Payment period</h2><p>In clause 2.2 the words "{pay} days" are replaced with '
        f'"{new_pay} days".</p><h2>2. Monthly fee</h2><p>In clause 2.1 the amount "INR {fee:,}" is '
        f'replaced with "INR {new_fee:,}".</p><h2>3. Other terms</h2><p>All other terms stay in '
        "full force, including the notice period in clause 7.</p>"
    )
    a.ask(
        "conflict",
        f"What monthly fee does {client} pay now, and what was it before the amendment?",
        [f"{new_fee:,}", f"{fee:,}"],
        1,
        also=[d.title],
    )
    a.ask(
        "conflict",
        f"Within how many days must {client} pay invoices after 1 December 2025?",
        [f"{new_pay} day"],
        1,
    )
    return [d, a]


def paper(m: Maker) -> list[Doc]:
    """A two-column research paper with a results table without lines."""
    r = m.r
    topic, tool = r.choice(
        [
            ("Frame Dropping for Wildlife Cameras", "SkipNet"),
            ("Leak Detection in City Water Pipes", "DripSense"),
            ("Short-Term Rain Forecasts for Small Farms", "RainLite"),
        ]
    )
    saved, clips, sites, params = r.randint(21, 58), r.randint(9, 80) * 100, r.randint(12, 60), 0
    params = r.randint(20, 95) * 1000
    fund, weeks, heavy = m.company("Trust"), r.randint(5, 20), r.randint(71, 96)
    d = Doc(f"{tool}: {topic}", "paper", "2025-08-20", columns=2)
    d.page(
        f"<h1>{topic}</h1><p>{m.name()}, {m.name()}<br>Institute for Field Sensing, {m.place()}</p>"
        f"<h2>Abstract</h2><p>We present {tool}, a small controller that decides when the main "
        f"model should run. It lowers energy use by {saved} percent. It has {params:,} parameters."
        f"</p>{m.para(extra=4)}<h2>1 Introduction</h2>{m.para(extra=5)}{m.para(extra=4)}"
        f"<h2>2 Related Work</h2>{m.para(extra=5)}<h2>3 Data</h2>"
        f"<p>The data set holds {clips:,} recordings from {sites} sites. Two experts labelled every "
        f"recording.</p>{m.para(extra=4)}"
    )
    scores = {n: r.randint(520, 940) / 10 for n in ("Always on", "Fixed timer", "Threshold", tool)}
    days = dict(zip(scores, r.sample(range(6, 48), 4), strict=True))
    p = d.page(
        "<h2>4 Results</h2><p>Table 1 compares four policies on the test sites.</p>"
        + m.table(
            [["Policy", "Score", "Battery days"]]
            + [[n, f"{s}", str(days[n])] for n, s in scores.items()],
            r.choice(["plain", "lines"]),
        )
        + f"<p>Table 1: Quality and battery life.</p>{m.para(extra=4)}<h2>5 Field study</h2>"
        f"<p>Twelve units ran for {weeks} weeks without a fault.</p>{m.para(extra=5)}"
        f"<h2>6 Limitations</h2><p>In heavy snow the controller called the model for {heavy} percent "
        f"of the recordings, because falling flakes look like movement.</p>{m.para(extra=4)}"
        f"<h2>7 Conclusion</h2>{m.para(extra=4)}<p>Funding: this work was supported by the {fund}."
        "</p>"
    )
    pick = r.choice(list(scores)[:3])
    d.ask(
        "table",
        f'What score did the "{pick}" policy reach in the {tool} paper?',
        [str(scores[pick])],
        p,
    )
    d.ask("table", f"How many battery days did {tool} itself achieve?", [str(days[tool])], p)
    d.ask("fact", f"Who paid for the {tool} research?", [fund], p)
    d.ask(
        "multi_part",
        f"For {tool}, how much energy is saved, how many sites gave data and how long was the "
        "field study?",
        [f"{saved}", f"{sites}", f"{weeks} week"],
    )
    d.ask(
        "fact",
        f"What goes wrong with {tool} in snowy weather, and why?",
        [str(heavy), "flake|movement|snow"],
        p,
    )
    d.ask("summary", f"Summarise the {tool} paper.", [f"{saved}", "energy"])
    return [d]


def handbook(m: Maker) -> list[Doc]:
    """A long document: many pages of rules of the same shape."""
    r, company = m.r, m.company("Foods")
    d = Doc(f"{company} Employee Handbook", "handbook", "2025-04-01")
    rules = [
        ("Annual leave", "Staff receive {n} days of paid annual leave in a calendar year.", "How many paid holidays do {c} employees get each year?", "{n} day", (12, 30)),
        ("Sick leave", "A medical certificate is needed when an illness lasts longer than {n} days.", "After how many days of illness does {c} want a doctor's note?", "{n} day", (2, 6)),
        ("Remote work", "Employees may work from home on up to {n} days a week with their manager's consent.", "How often can {c} staff work from home?", "{n} day", (1, 4)),
        ("Travel claims", "Claims for travel costs must reach the finance desk within {n} days of the trip.", "What is the deadline for {c} travel expense claims?", "{n} day", (10, 45)),
        ("Probation", "New employees serve a probation period of {n} months.", "How long is the trial period for new people at {c}?", "{n} month", (3, 9)),
        ("Training", "Each employee has a training budget of INR {n},000 a year.", "How much can a {c} employee spend on courses yearly?", "{n},000", (8, 60)),
        ("Notice period", "An employee who resigns gives {n} days' notice in writing.", "How many days before leaving must someone resign at {c}?", "{n} day", (30, 90)),
        ("Lost badges", "Replacing a lost entry badge costs INR {n}50.", "What does a new {c} badge cost if I lose mine?", "{n}50", (1, 9)),
        ("Parental leave", "Parental leave is {n} weeks for each parent.", "How long can a new father at {c} stay home?", "{n} week", (6, 26)),
        ("Overtime", "Overtime is paid at {n} percent of the hourly rate.", "What do {c} workers earn for extra hours?", "{n} percent|{n}%|{n} %", (125, 200)),
        ("Company car", "A company car is available from grade {n} upwards.", "Which grade do you need for a car at {c}?", "{n}", (5, 11)),
        ("Dress code", "Visitors to the production hall wear a helmet and safety shoes at all times.", "What must guests wear inside {c}'s production hall?", "helmet", (1, 2)),
    ]  # fmt: skip
    r.shuffle(rules)
    asked = set(r.sample(range(len(rules)), 6))
    for at in range(0, len(rules), 2):
        html = "" if at else f"<h1>{company} Employee Handbook</h1>"
        page = len(d.pages) + 1
        for k in (at, at + 1):
            name, rule, question, answer, span = rules[k]
            n = r.randint(*span)
            html += head(r, k + 1, name) + m.para(rule.format(n=n), extra=4) + m.para(extra=5)
            html += m.para(extra=5)
            if k in asked:
                has = [answer.format(n=n)] + (["shoes"] if name == "Dress code" else [])
                d.ask("fact", question.format(c=company), has, page)
        d.page(html)
    d.ask("missing", f"Does {company} give employees free lunch?", [])
    d.ask(
        "summary",
        f"What topics does the {company} handbook cover?",
        ["leave", "probation|notice|training|overtime"],
    )
    return [d]


def manual(m: Maker) -> list[Doc]:
    """A product manual: a table of error codes, steps, and a picture with values."""
    r = m.r
    product = f"{m.company('Pump')} {r.choice('ADKX')}{r.randint(2, 9)}00"
    codes = r.sample(range(11, 99), 5)
    meaning = r.sample(
        [
            ("Water tank empty", "Fill the tank and press Reset"),
            ("Motor too hot", "Switch off and wait 30 minutes"),
            ("Filter blocked", "Rinse the filter under cold water"),
            ("Door open", "Close the door until it clicks"),
            ("Low voltage", "Use a socket without an extension cable"),
            ("Sensor fault", "Call the service centre"),
        ],
        5,
    )
    weight, hours, warranty = r.randint(40, 290) / 10, r.choice([150, 250, 400]), r.randint(1, 5)
    d = Doc(f"{product} User Manual", "manual", "2025-01-20")
    steps = [
        "Unplug the unit",
        "Open the front cover",
        "Pull out the filter",
        "Rinse it",
        "Close it",
    ]
    d.page(
        f"<h1>{product}</h1><h2>User Manual</h2>{m.para(extra=3)}"
        f"<h2>Technical data</h2><div class='kv'><div>Weight</div><div>{weight} kg</div>"
        f"<div>Supply</div><div>230 V, 50 Hz</div><div>Guarantee</div><div>{warranty} years</div>"
        f"</div><h2>Cleaning</h2><p>Clean the filter after every {hours} hours of use.</p><ol>"
        + "".join(f"<li>{s}.</li>" for s in steps)
        + "</ol>"
    )
    p = d.page(
        "<h2>Error codes</h2>"
        + m.table(
            [["Code", "Meaning", "What to do"]]
            + [[f"E{c}", a, b] for c, (a, b) in zip(codes, meaning, strict=True)],
            r.choice(["ruled", "plain"]),
            numbers=False,
        )
        + m.para(extra=2)
    )
    flow = [(f"Level {i}", float(r.randint(5, 60))) for i in range(1, 5)]
    q = d.page(
        f"<h2>Flow rate</h2><p>Figure 1 shows the flow in litres per minute at each power level."
        f"</p>{picture(flow, 'Flow in litres per minute')}<p>Figure 1: Flow rate.</p>{m.para()}"
    )
    k = r.randrange(5)
    d.ask(
        "table",
        f"My {product} shows E{codes[k]}. What should I do?",
        [meaning[k][1].split(" and ")[0]],
        p,
    )
    d.ask(
        "table",
        f"What does error E{codes[(k + 1) % 5]} mean on the {product}?",
        [meaning[(k + 1) % 5][0]],
        p,
    )
    d.ask("fact", f"How heavy is the {product}?", [f"{weight} kg"], 1)
    d.ask("fact", f"How often should I clean the filter of the {product}?", [f"{hours} hour"], 1)
    d.ask(
        "picture",
        f"What is the flow rate of the {product} at level {k % 4 + 1}?",
        [f"{flow[k % 4][1]:g}"],
        q,
    )
    return [d]


def invoice(m: Maker) -> list[Doc]:
    r, seller, buyer = m.r, m.company("Supplies"), m.name()
    number, issued, due = f"INV-{r.randint(1000, 9999)}", m.day(2025), m.day(2026)
    items = r.sample(["Office chair", "Desk lamp", "Paper box", "Monitor arm", "Whiteboard"], 3)
    lines = [(n, r.randint(1, 12), r.randint(300, 9000) + r.choice([0, 0.5])) for n in items]
    total = sum(q * p for _, q, p in lines)
    tax = round(total * 0.18, 2)
    d = Doc(f"Invoice {number} {seller}", "invoice", "2025-10-05")
    d.page(
        f"<div class='row'><div><h1>{seller}</h1><p>{r.randint(1, 90)} Mill Road<br>{m.place()}</p>"
        f"</div><div><p><b>INVOICE</b><br>Invoice no: {number}<br>Date: {issued}<br>"
        f"Payment due: {due}</p></div></div><div class='row'><div><p><b>Bill to</b><br>{buyer}<br>"
        f"{m.place()}</p></div><div><p><b>Bank</b><br>First Harbour Bank</p></div></div>"
        + m.table(
            [["Item", "Qty", "Unit price", "Amount"]]
            + [[n, str(q), money(p), money(q * p)] for n, q, p in lines]
            + [["Subtotal", "", "", money(total)], ["GST 18%", "", "", money(tax)]]
            + [["Total due", "", "", money(total + tax)]],
            r.choice(["plain", "lines", "ruled"]),
        )
        + "<p>Thank you for your order.</p>"
    )
    d.ask("table", f"What is the total amount due on invoice {number}?", [money(total + tax)], 1)
    d.ask("fact", f"By when must invoice {number} be paid?", [due], 1)
    n, q, p = r.choice(lines)
    d.ask(
        "table",
        f"How many units of {n.lower()} are on invoice {number} and at what price each?",
        [f"{q}", money(p)],
        1,
    )
    return [d]


def cv(m: Maker) -> list[Doc]:
    """A CV: a side column next to the main column."""
    r, who = m.r, m.name()
    a, b, uni = m.company("Labs"), m.company("Systems"), m.place()
    grade, users, y = r.randint(70, 97) / 10, r.randint(2, 90) * 1000, r.randint(2016, 2021)
    skills = r.sample(["Python", "Go", "PostgreSQL", "Kubernetes", "React", "Rust", "Kafka"], 4)
    d = Doc(f"CV {who} {a.split()[0]}", "cv", "2025-09-01")
    d.page(
        f"<h1>{who}</h1><p>Backend engineer</p><div class='side'><div><h3>Skills</h3>"
        + "".join(f"<p>{s}</p>" for s in skills)
        + f"<h3>Languages</h3><p>English</p><p>German</p></div><div><h3>Experience</h3>"
        f"<p><b>{a}</b>, Senior Engineer, {y + 3} to today</p><p>Built a payment service used by "
        f"{users:,} people a day.</p><p><b>{b}</b>, Engineer, {y} to {y + 3}</p><p>Moved the "
        "reporting jobs to the cloud and cut their cost in half.</p><h3>Education</h3>"
        f"<p>B.Sc. Computer Science, University of {uni}, {y}. Grade {grade} of 10.</p></div></div>"
    )
    d.ask("fact", f"Where does {who} work at present according to the {a.split()[0]} CV?", [a], 1)
    d.ask(
        "multi_part",
        f"Which university did the person in the {a.split()[0]} CV attend and what was the grade?",
        [uni, str(grade)],
        1,
    )
    d.ask("fact", f"Which technical skills are on the {a.split()[0]} CV?", skills[:3], 1)
    return [d]


def notice(m: Maker) -> list[Doc]:
    """A government notice as a scan."""
    r, place = m.r, m.place()
    number, limit, fine = f"{r.randint(20, 400)}/2025", r.randint(20, 60), r.randint(5, 60) * 100
    start, phone = m.day(2026), m.name()
    d = Doc(f"Transport Notification {number.replace('/', '-')} {place}", "notice", "2025-12-01")
    d.scanned = True
    d.page(
        f"<h1>GOVERNMENT NOTICE</h1><p>No. {number}</p><p>Department of Transport, {place}</p>"
        f"<h2>Speed limit near schools</h2><p>With effect from {start} the speed limit within 200 "
        f"metres of every school in {place} is {limit} km per hour.</p><p>A driver who breaks this "
        f"limit pays a penalty of Rs. {fine}.</p><p>Ambulances and fire engines on duty are exempt."
        f"</p>{m.para(extra=3)}<p>Signed: {phone}, Secretary</p>"
    )
    d.ask("scan", f"How fast may I drive near a school in {place}?", [f"{limit} k"], 1)
    d.ask(
        "scan",
        f"From which date does the school speed limit in {place} apply, and what is the fine?",
        [start, f"{fine}|{fine:,}"],
        1,
    )
    d.ask(
        "scan", f"Who is exempt from the school speed limit in {place}?", ["ambulance", "fire"], 1
    )
    return [d]


def lab(m: Maker) -> list[Doc]:
    """A lab report: values next to their normal range, some out of range."""
    r, who = m.r, m.name()
    tests = [("Haemoglobin", "g/dL", 13.0, 17.0), ("Glucose, fasting", "mg/dL", 70.0, 100.0)]
    tests += [("Creatinine", "mg/dL", 0.7, 1.3), ("Vitamin D", "ng/mL", 30.0, 100.0)]
    tests += [("TSH", "mIU/L", 0.4, 4.0)]
    values = {t[0]: round(r.uniform(t[2] * 0.6, t[3] * 1.3), 1) for t in tests}
    number = f"LR-{r.randint(10000, 99999)}"
    d = Doc(f"Laboratory Report {number}", "lab", "2025-07-07")
    d.page(
        f"<h1>Dunmere Diagnostics</h1><div class='row'><div><p>Report: {number}<br>Name: {who}</p>"
        f"</div><div><p>Collected: {m.day(2025)}<br>Referred by: Dr. {m.name()}</p></div></div>"
        + m.table(
            [["Test", "Result", "Unit", "Reference range"]]
            + [[n, f"{values[n]}", u, f"{lo} - {hi}"] for n, u, lo, hi in tests],
            r.choice(["plain", "lines", "ruled"]),
        )
        + m.para(extra=2)
    )
    n, _unit, lo, hi = r.choice(tests)
    d.ask(
        "table",
        f"What is the {n} result in report {number} and what is the normal range?",
        [f"{values[n]}", f"{lo}", f"{hi}"],
        1,
    )
    out = [t[0] for t in tests if not t[2] <= values[t[0]] <= t[3]]
    if out:
        d.ask(
            "reasoning",
            f"Which tests in lab report {number} are outside the reference range?",
            [x.split(",")[0] for x in out],
            1,
        )
    return [d]


FAMILIES: list[Callable[[Maker], list[Doc]]] = [
    finance, contract, paper, handbook, manual, invoice, cv, notice, lab,
]  # fmt: skip

STYLE = """@page{size:A4;margin:17mm 15mm}
body{font:10.5pt/1.45 FONT;color:#111;margin:0}h1{font-size:19pt;margin:0 0 6pt}
h2{font-size:13.5pt;margin:12pt 0 4pt}h3{font-size:11.5pt;margin:8pt 0 3pt}p{margin:0 0 6pt}
.page{break-after:page}.page:last-child{break-after:auto}.two{column-count:2;column-gap:9mm;height:255mm;column-fill:auto}
.two h1,.two h1+p{column-span:all;text-align:center}
table{border-collapse:collapse;width:100%;margin:6pt 0}td,th{padding:3pt 5pt;text-align:left}
td.n,th.n{text-align:right}.ruled td,.ruled th{border:1px solid #333}
.lines tr:first-child th{border-bottom:1px solid #111}.lines{border-top:1px solid #111;border-bottom:1px solid #111}
.row,.side{display:flex;gap:12mm}.row>div{flex:1}.side>div:first-child{width:45mm}.side>div:last-child{flex:1}
.kv{display:grid;grid-template-columns:50mm 1fr;row-gap:3pt}"""


def make(seed: int, copies: int = 1) -> list[Doc]:
    """The documents of one seed: every kind, `copies` times, in a random order."""
    docs: list[Doc] = []
    m = Maker(seed)
    for copy in range(copies):
        if copy:
            m = Maker(seed * 1000 + copy)
        for family in FAMILIES:
            # two papers with one title and other numbers would make questions nobody can answer
            titles = {d.title for d in docs}
            for _ in range(20):
                made = family(m)
                if not titles & {d.title for d in made}:
                    docs += made
                    break
    m.r.shuffle(docs)
    return docs


def html_of(doc: Doc, r: random.Random) -> str:
    font = r.choice(
        ['"Liberation Sans"', '"Liberation Serif"', '"DejaVu Sans"', '"Liberation Sans"']
    )
    if font == '"DejaVu Sans"':  # a wide font: smaller, so a page still fits
        font = '"DejaVu Sans"; font-size:9pt'
    inner = "two" if doc.columns == 2 else "one"
    pages = "".join(f'<div class="page {inner}">{p}</div>' for p in doc.pages)
    return f"<!doctype html><meta charset=utf-8><style>{STYLE.replace('FONT', font)}</style>{pages}"


def write(seed: int, out: Path, copies: int = 1) -> int:
    out.mkdir(parents=True, exist_ok=True)
    docs = make(seed, copies)
    style = random.Random(seed)  # noqa: S311
    manifest, rows = [], []
    for i, doc in enumerate(docs, start=1):
        name = f"{i:02d}_{doc.family}"
        (out / f"{name}.html").write_text(html_of(doc, style), encoding="utf-8")
        manifest.append(
            {"file": f"{name}.pdf", "title": doc.title, "date": doc.date, "scanned": doc.scanned}
            | {"family": doc.family, "pages": len(doc.pages)}
        )
        for q in doc.questions:
            row: dict = {"id": f"s{seed}-{len(rows) + 1:03d}", "category": q.kind}
            row |= {"question": q.text, "note": doc.family, "today": "2026-02-10"}
            if q.kind == "missing":
                row |= {"expect_not_found": True}
            else:
                row |= {"expect": [{"doc": doc.title, "page": q.page}], "answer_has": q.has}
                row |= {"need_docs": [doc.title, *q.also]}
            rows.append(row)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    (out / "questions.jsonl").write_text(text, encoding="utf-8")
    print(f"seed {seed}: {len(docs)} documents, {len(rows)} questions in {out}")
    return len(rows)


def scan(out: Path) -> None:
    """Turn the PDFs marked "scanned" into pictures of their pages (a little noise, a tilt)."""
    import pdfplumber
    from PIL import Image

    for item in json.loads((out / "manifest.json").read_text(encoding="utf-8")):
        path = out / item["file"]
        if not item["scanned"]:
            continue
        images = []
        with pdfplumber.open(path) as pdf:
            if not any((p.extract_text() or "").strip() for p in pdf.pages):
                continue  # already a scan
            for page in pdf.pages:
                image = page.to_image(resolution=200).original.convert("L")
                noise = Image.effect_noise(image.size, 18).point(lambda v: min(255, v + 118))
                images.append(Image.blend(image, noise, 0.12).rotate(0.4, fillcolor=250))
        images[0].save(path, save_all=True, append_images=images[1:], resolution=200)
        print(f"scanned: {item['file']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("make", "scan"))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--copies", type=int, default=1, help="how many of each kind")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.step == "make":
        write(args.seed, Path(args.out), args.copies)
    else:
        scan(Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
