"""Synthetic data generator for the Audience Sentiment capstone.

Everything is fictional: the streaming service ("LumaStream"), titles, people.
Defects are injected on purpose so each exception path in the pipeline is exercised:

  * subscriber IDs in mixed formats ("SUB-00012", "sub00012", " SUB_00012 ", "Sub 12")
  * duplicate rows in viewing activity and duplicate subscriber rows per extract
  * malformed JSON lines, wrong types and missing keys in platform events
  * late-arriving events (event_ts days before the file date) and revised events
  * survey v1 -> v2 schema change (column renamed + new column) and one missing week
  * feedback documents: call transcripts, reviews, survey free text, PDFs in two
    layouts, a NEW third PDF layout in batch 2, and re-submitted duplicates

Output goes to data_generator/output/batch1 and batch2 mirroring the OneLake
landing folder layout. A ground-truth manifest is written for AI evaluation.

Usage:  python generate.py [--seed 42]
"""
import argparse
import csv
import datetime as dt
import io
import json
import pathlib
import random
import shutil

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas

OUT = pathlib.Path(__file__).parent / "output"
START = dt.date(2026, 10, 5)          # Monday, week 1
DAYS = 42                             # 6 weeks
BATCH2_FROM = START + dt.timedelta(days=35)   # week 6 lands in batch 2
MISSING_SURVEY_WEEK = 3
SURVEY_V2_FROM_WEEK = 4

REGIONS = {"North": ["UK", "Ireland"], "South": ["Spain", "Italy"],
           "East": ["Poland", "Czechia"], "West": ["France", "Portugal"]}
PLANS = ["Basic", "Standard", "Premium"]
AGE_BANDS = ["18-24", "25-34", "35-44", "45-54", "55+"]
DEVICES = [("SmartTV", "TizenOS"), ("SmartTV", "webOS"), ("Mobile", "iOS"),
           ("Mobile", "Android"), ("Web", "Chrome"), ("Console", "XStation"),
           ("Tablet", "iPadOS")]
GENRES = ["Drama", "Comedy", "Thriller", "Documentary", "Sci-Fi", "Kids", "Sport", "Romance"]
TITLE_A = ["Ember", "Quiet", "Night", "Silver", "Hollow", "Paper", "Last", "Glass",
           "Northern", "Lantern", "Velvet", "Iron", "Crimson", "Salt", "Winter"]
TITLE_B = ["Coast", "Orbit", "Harbor", "Line", "Garden", "Signal", "Frontier", "Kingdom",
           "Archive", "Season", "Circuit", "Meridian", "Tide", "Atlas", "Hour"]
FIRST = ["Asha", "Ben", "Chloe", "Dev", "Elena", "Femi", "Gus", "Hana", "Ivo", "Jun",
         "Kira", "Luca", "Maya", "Nico", "Omar", "Priya", "Quinn", "Rosa", "Sami", "Tara",
         "Uma", "Viktor", "Wen", "Ximena", "Yusuf", "Zoe"]
AGENTS = ["Agent Lena", "Agent Marco", "Agent Ade", "Agent Sofia", "Agent Tom"]

# themes -> (taxonomy topic, negative phrases, positive phrases)
THEMES = {
    "streaming_quality": (
        ["the picture keeps buffering every few minutes", "the stream drops to blurry low resolution in the evenings",
         "playback freezes during the most important scenes", "the video stutters even though my broadband is fast"],
        ["the picture quality in 4K is stunning", "streams start instantly and never buffer",
         "the HDR looks fantastic on my TV"]),
    "app_stability": (
        ["the app crashes when I open the downloads page", "I get logged out every other day",
         "the TV app freezes on the home screen and I have to restart it", "error code LS-504 keeps appearing"],
        ["the new app version feels fast and stable", "login is quick and I have not seen a crash in weeks"]),
    "content_library": (
        ["the catalogue feels thin compared to last year", "my favourite series was removed without warning",
         "there are hardly any new films this month"],
        ["the library has so many great originals", "I love the new documentaries", "there is always something new to watch"]),
    "pricing_billing": (
        ["the price went up again and I do not see more value", "I was charged twice this month",
         "the Premium upgrade is far too expensive"],
        ["the price is fair for what you get", "billing is clear and simple"]),
    "ads": (
        ["the Basic plan now has far too many adverts", "the same advert plays three times in one episode",
         "adverts interrupt the film at the worst moments"],
        ["the adverts are short and not intrusive"]),
    "recommendations": (
        ["the recommendations are completely irrelevant to what I watch", "the home page keeps pushing kids shows to me"],
        ["the recommendations are spot on", "the personalised rows help me find new shows"]),
    "customer_support": (
        ["support took three days to answer my email", "the chat agent could not solve my problem"],
        ["the support agent fixed my issue in minutes", "customer service was friendly and helpful"]),
    "subtitles_audio": (
        ["the subtitles are out of sync", "the audio is too quiet compared to the adverts"],
        ["the subtitle options are excellent", "the surround sound mix is great"]),
    "device_compatibility": (
        ["the app does not work properly on my older smart TV", "casting to my TV fails half the time"],
        ["it works perfectly on all my devices"]),
    "live_events": (
        ["the live match lagged behind by almost a minute", "the live stream crashed at kick-off"],
        ["the live football coverage was smooth and exciting"]),
}
TOPICS = list(THEMES)


def week_of(d):
    return (d - START).days // 7 + 1


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.subs = []
        self.content = []
        self.truth = []

    # ---------------- subscribers ----------------
    def messy_id(self, n):
        r = self.r.random()
        if r < 0.55:
            return f"SUB-{n:05d}"
        if r < 0.70:
            return f"sub{n:05d}"
        if r < 0.82:
            return f" SUB_{n:05d} "
        if r < 0.92:
            return f"Sub {n}"
        return f"SUB-{n:05d}".lower()

    def make_subscribers(self, n=500):
        for i in range(1, n + 1):
            region = self.r.choice(list(REGIONS))
            dev = self.r.choice(DEVICES)
            plan = self.r.choices(PLANS, weights=[45, 35, 20])[0]
            # latent experience: SmartTV/TizenOS on the old app build is the "bad" cohort
            bad = (dev == ("SmartTV", "TizenOS")) or self.r.random() < 0.12
            self.subs.append({
                "n": i, "first_name": self.r.choice(FIRST), "region": region,
                "country": self.r.choice(REGIONS[region]), "plan_tier": plan,
                "age_band": self.r.choice(AGE_BANDS),
                "signup_date": (dt.date(2022, 1, 1) + dt.timedelta(days=self.r.randint(0, 1700))).isoformat(),
                "device": dev, "bad": bad, "status": "active",
                "joined_week": 1 if i <= 470 else self.r.randint(2, 6),
                "churn_week": self.r.randint(3, 6) if self.r.random() < 0.04 else None,
            })

    def subscriber_extracts(self):
        files = {}
        for w in range(1, 7):
            extract_date = START + dt.timedelta(days=7 * (w - 1))
            rows = []
            for s in self.subs:
                if s["joined_week"] > w:
                    continue
                if w == 3 and s["n"] % 37 == 0:          # plan upgrade -> SCD2 change
                    s["plan_tier"] = "Premium" if s["plan_tier"] != "Premium" else "Standard"
                if w == 5 and s["n"] % 53 == 0:
                    s["region"] = self.r.choice(list(REGIONS))
                    s["country"] = self.r.choice(REGIONS[s["region"]])
                status = "cancelled" if s["churn_week"] and w >= s["churn_week"] else "active"
                row = [self.messy_id(s["n"]), s["first_name"], s["region"], s["country"], s["plan_tier"],
                       s["age_band"], s["signup_date"], status, extract_date.isoformat()]
                rows.append(row)
                if self.r.random() < 0.015:              # same subscriber twice, different ID format
                    rows.append([self.messy_id(s["n"])] + row[1:])
            self.r.shuffle(rows)
            files[extract_date] = (["subscriber_id", "first_name", "region", "country", "plan_tier",
                                    "age_band", "signup_date", "status", "extract_date"], rows)
        return files

    # ---------------- content ----------------
    def make_content(self, n=60):
        seen = set()
        while len(self.content) < n:
            t = f"{self.r.choice(TITLE_A)} {self.r.choice(TITLE_B)}"
            if t in seen:
                continue
            seen.add(t)
            ctype = self.r.choices(["Series", "Movie", "Documentary", "Live"], weights=[45, 35, 15, 5])[0]
            self.content.append({
                "content_id": f"C{len(self.content) + 1:04d}", "title": t,
                "genre": "Sport" if ctype == "Live" else self.r.choice(GENRES),
                "content_type": ctype, "release_year": self.r.randint(2015, 2026),
                "duration_min": {"Series": 45, "Movie": 110, "Documentary": 60, "Live": 120}[ctype]
                + self.r.randint(-10, 15),
                "is_original": self.r.random() < 0.3,
            })

    # ---------------- viewing ----------------
    def viewing(self):
        files = {}
        vid = 0
        for d in range(DAYS):
            day = START + dt.timedelta(days=d)
            w = week_of(day)
            rows = []
            active = [s for s in self.subs if s["joined_week"] <= w and not (s["churn_week"] and w >= s["churn_week"])]
            for _ in range(self.r.randint(440, 520)):
                s = self.r.choice(active)
                c = self.r.choice(self.content)
                vid += 1
                dev = s["device"] if self.r.random() < 0.75 else self.r.choice(DEVICES)
                start = dt.datetime.combine(day, dt.time(self.r.choice([7, 12, 18, 19, 20, 21, 22]), self.r.randint(0, 59)))
                minutes = round(min(c["duration_min"], max(1, self.r.gauss(c["duration_min"] * (0.45 if s["bad"] else 0.7), 18))), 1)
                buffering = self.r.randint(3, 12) if s["bad"] else self.r.randint(0, 3)
                row = [f"V{vid:07d}", self.messy_id(s["n"]), c["content_id"], dev[0], dev[1],
                       start.isoformat(), minutes, "Y" if minutes >= 0.9 * c["duration_min"] else "N",
                       self.r.choice([1080, 2160, 720]) if not s["bad"] else self.r.choice([480, 720]), buffering]
                if self.r.random() < 0.004:
                    row[6] = -abs(row[6])                    # invalid watch minutes -> DQ
                if self.r.random() < 0.003:
                    row[2] = "C9999"                         # unknown content -> DQ / orphan
                rows.append(row)
                if self.r.random() < 0.02:                   # exact duplicate row
                    rows.append(list(row))
            files[day] = (["view_id", "subscriber_id", "content_id", "device_type", "os", "start_ts",
                           "watch_minutes", "completed", "bitrate_kbps", "buffering_events"], rows)
        return files

    # ---------------- platform events ----------------
    def events(self):
        per_file = {START + dt.timedelta(days=d): [] for d in range(DAYS)}
        eid = 0
        all_events = []
        for d in range(DAYS):
            day = START + dt.timedelta(days=d)
            for _ in range(self.r.randint(220, 260)):
                s = self.r.choice(self.subs)
                eid += 1
                etype = self.r.choices(["app_start", "play_start", "buffering", "playback_error", "crash", "search", "login"],
                                       weights=[20, 30, 15 + (25 if s["bad"] else 0), 4 + (8 if s["bad"] else 0),
                                                1 + (4 if s["bad"] else 0), 15, 10])[0]
                ts = dt.datetime.combine(day, dt.time(self.r.randint(6, 23), self.r.randint(0, 59), self.r.randint(0, 59)))
                ev = {"event_id": f"E{eid:08d}", "event_ts": ts.isoformat() + "Z", "subscriber_id": self.messy_id(s["n"]),
                      "event_type": etype, "session_id": f"S{self.r.randint(1, 10**7):08d}",
                      "device": {"type": s["device"][0], "os": s["device"][1],
                                 "app_version": "4.2.0" if s["device"] == ("SmartTV", "TizenOS") else self.r.choice(["5.0.1", "5.1.0"])},
                      "latency_ms": int(self.r.gauss(2400 if s["bad"] else 800, 300)),
                      "error_code": ("LS-504" if etype in ("playback_error", "crash") else None)}
                file_day = day
                if d < DAYS - 1 and self.r.random() < 0.03:     # arrives in next day's file
                    file_day = day + dt.timedelta(days=1)
                per_file[file_day].append(json.dumps(ev))
                all_events.append((day, ev))
        # batch 2: late-arriving events from weeks 4-5 delivered in week-6 files, plus revisions
        b2_days = [d for d in per_file if d >= BATCH2_FROM]
        late_pool = [e for (day, e) in all_events if START + dt.timedelta(days=21) <= day < BATCH2_FROM]
        for ev in self.r.sample(late_pool, 60):              # revised version of an existing event
            rev = dict(ev, latency_ms=ev["latency_ms"] + 5000, error_code="LS-504", event_type="playback_error",
                       revision=2)
            per_file[self.r.choice(b2_days)].append(json.dumps(rev))
        for i in range(120):                                  # brand-new events with old timestamps
            s = self.r.choice(self.subs)
            eid += 1
            day = START + dt.timedelta(days=self.r.randint(21, 34))
            ts = dt.datetime.combine(day, dt.time(self.r.randint(6, 23), self.r.randint(0, 59)))
            ev = {"event_id": f"E{eid:08d}", "event_ts": ts.isoformat() + "Z", "subscriber_id": self.messy_id(s["n"]),
                  "event_type": "buffering", "session_id": f"S{self.r.randint(1, 10**7):08d}",
                  "device": {"type": s["device"][0], "os": s["device"][1], "app_version": "4.2.0"},
                  "latency_ms": int(self.r.gauss(2600, 300)), "error_code": None}
            per_file[self.r.choice(b2_days)].append(json.dumps(ev))
        # malformed records
        for day, lines in per_file.items():
            for _ in range(self.r.randint(2, 6)):
                kind = self.r.random()
                base = self.r.choice(lines) if lines else "{}"
                if kind < 0.4:
                    bad = base[: self.r.randint(10, len(base) - 5)]           # truncated
                elif kind < 0.65:
                    bad = base.replace('"latency_ms": ', '"latency_ms": "fast-', 1).replace(', "error_code"', '", "error_code"', 1)
                elif kind < 0.85:
                    obj = json.loads(base)
                    obj.pop("event_id", None)                                  # missing key -> DQ quarantine
                    obj["event_id"] = None
                    bad = json.dumps(obj)
                else:
                    bad = "<html>502 Bad Gateway</html>"
                lines.insert(self.r.randint(0, len(lines)), bad)
            self.r.shuffle(lines)
        return per_file

    # ---------------- surveys ----------------
    def surveys(self):
        files = {}
        rid = 0
        for w in range(1, 7):
            if w == MISSING_SURVEY_WEEK:
                continue
            sdate = START + dt.timedelta(days=7 * w - 1)          # Sunday
            v2 = w >= SURVEY_V2_FROM_WEEK
            header = ["response_id", "subscriber_id", "survey_date", "nps_score",
                      "csat_score" if v2 else "satisfaction_1to5", "content_rating", "streaming_quality_rating"]
            header += ["would_recommend", "comments"] if v2 else ["comments"]
            rows = []
            for s in self.r.sample(self.subs, 80):
                rid += 1
                base = 2.4 if s["bad"] else 4.0
                if s["plan_tier"] == "Basic":
                    base -= 0.4
                csat = max(1, min(5, round(self.r.gauss(base, 0.8))))
                nps = max(0, min(10, round(self.r.gauss(csat * 2, 1.5))))
                sq = max(1, min(5, round(self.r.gauss(2.0 if s["bad"] else 4.2, 0.7))))
                comment = ""
                if self.r.random() < 0.45:
                    comment, _, _ = self.feedback_sentences(s, n=self.r.randint(1, 2))
                row = [f"R{rid:06d}", self.messy_id(s["n"]), sdate.isoformat(), nps, csat,
                       max(1, min(5, round(self.r.gauss(3.8, 0.9)))), sq]
                row += (["Y" if nps >= 7 else "N", comment] if v2 else [comment])
                rows.append(row)
            files[(sdate, v2)] = (header, rows)
        return files

    # ---------------- feedback text ----------------
    def feedback_sentences(self, s, n=2):
        neg_bias = 0.75 if s["bad"] else (0.5 if s["plan_tier"] == "Basic" else 0.3)
        themes, sents, polarity = [], [], []
        for _ in range(n):
            if s["bad"] and self.r.random() < 0.6:
                theme = self.r.choice(["streaming_quality", "app_stability", "device_compatibility"])
            elif s["plan_tier"] == "Basic" and self.r.random() < 0.4:
                theme = self.r.choice(["ads", "pricing_billing"])
            else:
                theme = self.r.choice(TOPICS)
            neg, pos = THEMES[theme]
            is_neg = self.r.random() < neg_bias
            phrase = self.r.choice(neg if is_neg else pos)
            title = self.r.choice(self.content)["title"]
            lead = self.r.choice(["Honestly", "To be fair", "Overall", "Lately", "This week", "Since the update"])
            sents.append(f"{lead}, {phrase}" + (f" while watching {title}." if self.r.random() < 0.5 else "."))
            themes.append(theme)
            polarity.append(-1 if is_neg else 1)
        text = " ".join(sents)
        self.last_true_score = round(sum(polarity) / len(polarity), 3)
        label = "negative" if all(p < 0 for p in polarity) else "positive" if all(p > 0 for p in polarity) else "mixed"
        return text, sorted(set(themes)), label

    def documents(self):
        """Return list of (batch, relative_path, bytes, truth_row)."""
        docs = []
        did = 0

        def pick_day(batch):
            if batch == 1:
                return START + dt.timedelta(days=self.r.randint(0, 34))
            return BATCH2_FROM + dt.timedelta(days=self.r.randint(0, 6))

        def add(batch, kind, make):
            nonlocal did
            did += 1
            s = self.r.choice(self.subs)
            day = pick_day(batch)
            text, themes, label = self.feedback_sentences(s, n=self.r.randint(2, 4))
            path, data = make(did, s, day, text)
            docs.append((batch, path, data, {"doc_id": did, "file": path, "subscriber_n": s["n"],
                                              "date": day.isoformat(), "doc_kind": kind, "true_sentiment": label,
                                              "true_score": self.last_true_score,
                                              "true_topics": themes, "duplicate_of": None}))

        def transcript(i, s, day, text):
            sentences = [x.strip() + "." for x in text.split(".") if x.strip()]
            agent = self.r.choice(AGENTS)
            lines = [f"CALL TRANSCRIPT  |  LumaStream Customer Care", f"Call ID: CALL-{i:05d}",
                     f"Date: {day.isoformat()}", f"Customer account: {self.messy_id(s['n'])}",
                     f"Handled by: {agent}", "", f"{agent}: Thank you for calling LumaStream, how can I help today?"]
            for sent in sentences:
                lines.append(f"Customer: {sent}")
                lines.append(f"{agent}: " + self.r.choice(["I understand, let me look into that.", "I am sorry to hear that.",
                                                          "Thanks for letting us know.", "That is great to hear!"]))
            lines += [f"Customer: {self.r.choice(['Thanks for your help.', 'Please sort it out soon.', 'Okay, bye.'])}",
                      f"{agent}: Have a good day.", "[END OF CALL]"]
            return f"call_transcripts/CALL-{i:05d}_{day:%Y%m%d}.txt", "\n".join(lines).encode()

        def review(i, s, day, text):
            c = self.r.choice(self.content)
            body = (f"Content Review\nTitle: {c['title']} ({c['content_id']})\nReviewer: {self.messy_id(s['n'])}\n"
                    f"Posted: {day.isoformat()}\nStars: {self.r.randint(1, 5)}/5\n\n{text}\n")
            return f"content_reviews/REV-{i:05d}.txt", body.encode()

        def freetext(i, s, day, text):
            body = (f"LumaStream feedback portal export\nsubmission_id=SFT-{i:05d}\nsubscriber={self.messy_id(s['n'])}\n"
                    f"submitted_on={day.isoformat()}\nchannel=web_form\n---\n{text}\n")
            return f"survey_freetext/SFT-{i:05d}.txt", body.encode()

        def pdf_a(i, s, day, text):
            return f"feedback_pdfs/FORM-A-{i:05d}.pdf", self.pdf_layout_a(i, s, day, text)

        def pdf_b(i, s, day, text):
            return f"feedback_pdfs/LETTER-B-{i:05d}.pdf", self.pdf_layout_b(i, s, day, text)

        def pdf_c(i, s, day, text):
            return f"feedback_pdfs/PARTNER-C-{i:05d}.pdf", self.pdf_layout_c(i, s, day, text)

        for _ in range(38): add(1, "call_transcript", transcript)
        for _ in range(34): add(1, "content_review", review)
        for _ in range(22): add(1, "survey_free_text", freetext)
        for _ in range(18): add(1, "pdf_form_a", pdf_a)
        for _ in range(12): add(1, "pdf_letter_b", pdf_b)
        for _ in range(4): add(2, "call_transcript", transcript)
        for _ in range(4): add(2, "content_review", review)
        for _ in range(3): add(2, "survey_free_text", freetext)
        for _ in range(7): add(2, "pdf_partner_c_NEW_LAYOUT", pdf_c)
        # re-submitted duplicates: same content, new file name (some with whitespace/case noise)
        originals = [d for d in docs if d[1].endswith(".txt")]
        for orig in self.r.sample(originals, 9):
            did += 1
            batch, path, data, truth = orig
            noisy = data.decode()
            if self.r.random() < 0.5:
                noisy = noisy.replace("  ", " ").replace("\n", "\r\n")
            folder, name = path.split("/")
            new_path = f"{folder}/RESUBMIT-{did:05d}_{name}"
            nb = 2 if self.r.random() < 0.45 else batch
            docs.append((nb, new_path, noisy.encode(),
                         dict(truth, doc_id=did, file=new_path, duplicate_of=path)))
        return docs

    # ---------------- PDFs ----------------
    @staticmethod
    def _wrap(c, text, x, y, width_chars=88, leading=14):
        words, line = text.split(), ""
        for w in words:
            if len(line) + len(w) + 1 > width_chars:
                c.drawString(x, y, line)
                y -= leading
                line = w
            else:
                line = (line + " " + w).strip()
        if line:
            c.drawString(x, y, line)
            y -= leading
        return y

    def pdf_layout_a(self, i, s, day, text):
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(2 * cm, 27.5 * cm, "LumaStream - Viewer Feedback Form")
        c.setFont("Helvetica", 10)
        fields = [("Form reference", f"FORM-A-{i:05d}"), ("Subscriber ID", self.messy_id(s["n"])),
                  ("Date received", day.isoformat()), ("Plan", s["plan_tier"]),
                  ("Device used", f"{s['device'][0]} / {s['device'][1]}")]
        y = 26 * cm
        for k, v in fields:
            c.rect(2 * cm, y - 4, 16 * cm, 18)
            c.drawString(2.2 * cm, y, f"{k}:")
            c.drawString(7 * cm, y, str(v))
            y -= 22
        c.setFont("Helvetica-Bold", 11)
        c.drawString(2 * cm, y - 10, "Your comments")
        c.setFont("Helvetica", 10)
        self._wrap(c, text, 2 * cm, y - 30)
        c.showPage()
        c.setFont("Helvetica", 9)
        c.drawString(2 * cm, 27 * cm, "Page 2 - Office use only. Scanned by mailroom. No further comments.")
        c.save()
        return buf.getvalue()

    def pdf_layout_b(self, i, s, day, text):
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        c.setFont("Times-Roman", 11)
        c.drawString(13 * cm, 27.5 * cm, f"{day:%d %B %Y}")
        c.drawString(2 * cm, 26.5 * cm, "To: LumaStream Customer Relations")
        c.drawString(2 * cm, 25.9 * cm, f"Re: my account {self.messy_id(s['n'])}")
        c.drawString(2 * cm, 24.8 * cm, "Dear LumaStream team,")
        y = self._wrap(c, text, 2 * cm, 24 * cm, width_chars=80, leading=15)
        c.drawString(2 * cm, y - 20, "Yours sincerely,")
        c.drawString(2 * cm, y - 36, s["first_name"])
        c.drawString(2 * cm, 2 * cm, f"Letter ref LETTER-B-{i:05d}")
        c.save()
        return buf.getvalue()

    def pdf_layout_c(self, i, s, day, text):
        """NEW layout from a device-partner: landscape, two columns, different field names."""
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(A4[1], A4[0]))
        c.setFillColorRGB(0.1, 0.2, 0.45)
        c.rect(0, 19 * cm, 29.7 * cm, 2 * cm, fill=1)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(1.5 * cm, 19.7 * cm, "Partner Experience Report - TV Device Programme")
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica", 9)
        meta = [("Report #", f"PARTNER-C-{i:05d}"), ("Household acct", self.messy_id(s["n"])),
                ("Observed", day.strftime("%Y/%m/%d")), ("Handset/TV", f"{s['device'][0]} {s['device'][1]}"),
                ("Partner", "Northwind Displays (fictional)")]
        y = 17.8 * cm
        for k, v in meta:
            c.drawString(1.5 * cm, y, k)
            c.drawString(4.5 * cm, y, str(v))
            y -= 16
        c.setFont("Helvetica-Bold", 10)
        c.drawString(12 * cm, 17.8 * cm, "Customer verbatim")
        c.setFont("Helvetica", 9)
        self._wrap(c, text, 12 * cm, 17.2 * cm, width_chars=70, leading=12)
        c.save()
        return buf.getvalue()


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    g = Gen(args.seed)
    if OUT.exists():
        shutil.rmtree(OUT)
    g.make_subscribers()
    g.make_content()

    def bdir(d):
        return OUT / ("batch2" if d >= BATCH2_FROM else "batch1")

    stats = {"subscriber_rows": 0, "viewing_rows": 0, "event_lines": 0, "survey_rows": 0, "documents": 0}
    for d, (h, rows) in g.subscriber_extracts().items():
        write_csv(bdir(d) / "subscribers" / f"subscribers_{d:%Y%m%d}.csv", h, rows)
        stats["subscriber_rows"] += len(rows)
    # content catalogue is reference data shipped once in batch 1
    write_csv(OUT / "batch1" / "content" / "content_catalog.csv",
              ["content_id", "title", "genre", "content_type", "release_year", "duration_min", "is_original"],
              [[c[k] for k in ["content_id", "title", "genre", "content_type", "release_year", "duration_min", "is_original"]]
               for c in g.content])
    for d, (h, rows) in g.viewing().items():
        write_csv(bdir(d) / "viewing" / f"viewing_{d:%Y%m%d}.csv", h, rows)
        stats["viewing_rows"] += len(rows)
    for d, lines in g.events().items():
        p = bdir(d) / "events" / f"events_{d:%Y%m%d}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        stats["event_lines"] += len(lines)
    for (d, v2), (h, rows) in g.surveys().items():
        write_csv(bdir(d) / "surveys" / f"survey_{'v2' if v2 else 'v1'}_{d:%Y%m%d}.csv", h, rows)
        stats["survey_rows"] += len(rows)
    truth = []
    for batch, rel, data, t in g.documents():
        p = OUT / f"batch{batch}" / "feedback" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        t["batch"] = batch
        t["subscriber_id"] = f"SUB-{t.pop('subscriber_n'):05d}"
        truth.append(t)
        stats["documents"] += 1
    # broken documents in batch 2: a corrupt PDF and an image-only "scan" with no text layer
    bad_dir = OUT / "batch2" / "feedback" / "feedback_pdfs"
    (bad_dir / "FORM-A-99901_CORRUPT.pdf").write_bytes(b"%PDF-1.4\n%\xe2\xe3 truncated upload " + bytes(range(256)) * 4)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFillColorRGB(0.85, 0.85, 0.85)
    c.rect(2 * cm, 5 * cm, 17 * cm, 20 * cm, fill=1)
    c.save()
    (bad_dir / "SCAN-99902_IMAGE_ONLY.pdf").write_bytes(buf.getvalue())
    stats["documents"] += 2
    gt = OUT / "ground_truth" / "feedback_ground_truth.json"
    gt.parent.mkdir(parents=True, exist_ok=True)
    gt.write_text(json.dumps(truth, indent=1))
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
