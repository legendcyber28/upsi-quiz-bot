#!/usr/bin/env python3
"""DevSpace UP SI quiz bot.

One file, two modes:
  slot  - post the scheduled content for a slot (morning quiz, night quiz, one-liners)
  poll  - read Telegram updates and answer commands / record poll answers

State (scores, streaks, wrong answers, spaced-repetition boxes, poll->question map)
lives in state.json and is committed back to the repo by the workflow.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "state.json")
QUESTIONS_PATH = os.path.join(HERE, "questions.json")

POLLS_PER_QUIZ = int(os.environ.get("POLLS_PER_QUIZ", "10"))
OPEN_PERIOD = int(os.environ.get("OPEN_PERIOD", "900"))
ADMIN_IDS = [x for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x]

SECTION_MIX = [
    ("General Hindi", 3),
    ("Law, Constitution & GK", 3),
    ("Numerical & Mental Ability", 2),
    ("Mental Aptitude & Reasoning", 2),
]

SRS_DAYS = {1: 1, 2: 2, 3: 7, 4: 15, 5: 30}


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- Telegram API
def api(method, payload=None, params=None):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # keep the body, Telegram explains the error
        body = exc.read().decode("utf-8", "replace")
        log("HTTP", exc.code, body[:400])
        return json.loads(body) if body.strip().startswith("{") else {"ok": False, "description": body}
    except Exception as exc:  # noqa: BLE001
        log("api error", method, exc)
        return {"ok": False, "description": str(exc)}


def send_message(chat_id, text):
    return api("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})


def send_poll(chat_id, q, anonymous=False, open_period=OPEN_PERIOD, quiz=True):
    payload = {
        "chat_id": chat_id,
        "question": q["q"][:300],
        "options": [o[:100] for o in q["options"]],
        "type": "quiz" if quiz else "regular",
        "is_anonymous": anonymous,
        "open_period": open_period,
    }
    if not quiz:
        return api("sendPoll", payload)
    payload["correct_option_id"] = q["correct"]
    expl = expl_for(q)
    tag = f" [{q['paper']}, Q{q['qno']}]"
    if len(expl) + len(tag) > 200:
        expl = expl[: 200 - len(tag)].rstrip() + tag
    else:
        expl = expl + tag
    payload["explanation"] = expl
    return api("sendPoll", payload)


# ---------------------------------------------------------------- state
def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:  # noqa: BLE001
            log("state.json unreadable, starting fresh")
    return {}


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)


def load_questions():
    with open(QUESTIONS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def pollable(qs):
    return [q for q in qs if len(q["q"]) <= 300 and all(len(o) <= 100 for o in q["options"])]


# ---------------------------------------------------------------- selection
def pick_questions(qs, day, slot_index, count):
    """Deterministic mix by section, rotating with the date."""
    usable = pollable(qs)
    picked = []
    for section, n in SECTION_MIX:
        pool = [q for q in usable if q["section"] == section]
        if not pool:
            continue
        start = (day * 7 + slot_index * 3) % len(pool)
        for i in range(n):
            picked.append(pool[(start + i) % len(pool)])
    return picked[:count]


def srs_due(state, user_id):
    today = date.today()
    boxes = state.get("srs", {}).get(str(user_id), {})
    due = []
    for qid, box in boxes.items():
        nxt = box.get("next")
        if not nxt:
            continue
        if datetime.fromisoformat(nxt).date() <= today:
            due.append(qid)
    return due


# ---------------------------------------------------------------- posting
def post_quiz(state, qs, chat_id, count, anonymous, open_period=OPEN_PERIOD, slot=None):
    day = date.today().toordinal()
    picked = pick_questions(qs, day, 0 if slot == "morning" else 1, count)
    sent = []
    state.setdefault("polls", {})
    for q in picked:
        res = send_poll(chat_id, q, anonymous=anonymous, open_period=open_period)
        if res.get("ok"):
            pid = res["result"]["poll"]["id"]
            state["polls"][pid] = q["id"]
            sent.append(q["id"])
        else:
            log("poll failed:", res.get("description"))
        time.sleep(1)
    if slot:
        state.setdefault("posted", {}).setdefault(str(date.today()), {})[slot] = sent
        lines = ["✅ *Aaj ke jawab*"]
        for i, qid in enumerate(sent, 1):
            q = next((x for x in qs if x["id"] == qid), None)
            if q:
                lines.append(f"{i}. {q['options'][q['correct']]}  [{_ref(q)}]")
        if len(lines) > 1:
            send_message(chat_id, "\n".join(lines)[:4000])
    return sent


def slot_morning(state, qs):
    send_message(
        CHAT_ID,
        "🌅 *Aaj ka target*\n\n"
        "1. Hindi: 15 min (aaj ka quiz + ek PYQ ka explanation padho)\n"
        "2. Moolvidhi/GK: 15 min\n"
        "3. Maths + Reasoning: 15 min\n"
        "4. Raat 7 baje ka quiz zaroor do — usme aaj ke weak topics se sawaal aayenge.\n\n"
        "Quiz ke baad /progress se apna score dekho.",
    )
    post_quiz(state, qs, CHAT_ID, POLLS_PER_QUIZ, anonymous=False, slot="morning")


def slot_night(state, qs):
    post_quiz(state, qs, CHAT_ID, POLLS_PER_QUIZ, anonymous=False, slot="night")


HINDI_SECTIONS = {"General Hindi"}


def expl_for(q):
    """Hindi section -> Hindi explanation; other subjects -> English (Hindi legal terms kept)."""
    if q["section"] in HINDI_SECTIONS:
        return (q.get("explanation") or "").strip()
    return (q.get("explanation_en") or q.get("explanation") or "").strip()


def _ref(q):
    paper = q["paper"].replace("UP Police SI 2026, ", "").replace(" Mar", " March")
    return f"UP SI 2026 | {paper} | Q{q['qno']}"


def _block(n, q):
    opts = "\n".join(f"({k}) {o}" for k, o in zip("कखगघ", q["options"]))
    expl = expl_for(q)
    if len(expl) > 220:
        expl = expl[:217].rstrip() + "..."
    return (f"Q{n}. {q['q']}\n{opts}\n\n"
            f"✅ उत्तर: ({'कखगघ'[q['correct']]}) {q['options'][q['correct']]}\n\n"
            f"💡 कारण: {expl}\n\n"
            f"📌 {_ref(q)}")


def slot_oneliners(state, qs):
    """Daily PYQ series: subject-wise sections, 2-4 messages, then quick revision."""
    log = state.setdefault("notes_log", [])
    day = date.today().toordinal()
    usable = pollable(qs)
    sections = [("सामान्य हिंदी", "General Hindi"),
                ("विधि, संविधान व सामान्य ज्ञान", "Law, Constitution & GK"),
                ("संख्यात्मक व मानसिक योग्यता", "Numerical & Mental Ability"),
                ("मानसिक अभिरुचि व तर्क", "Mental Aptitude & Reasoning")]
    picked = []
    for _, key in sections:
        pool = [q for q in usable if q["section"] == key]
        if not pool:
            continue
        start = (day * 3) % max(1, len(pool) - 5)
        picked.append((key, pool[start:start + 5]))

    header = ("📚 UPSI DAILY PYQ SERIES\n"
              + "स्रोत: UP Police SI 2026 (memory-based paper) — single source\n")

    n = 0
    LIMIT = 3600
    chunk = [header]
    size = len(header)
    for idx, ((title, _), group) in enumerate(zip(sections, [g for _, g in picked]), 1):
        if not group:
            continue
        sec_head = f"━━━━━━━━━━━━━━━━\nSECTION {idx}: {title}\n"
        if size + len(sec_head) > LIMIT:
            send_message(CHAT_ID, "\n".join(chunk))
            chunk, size = [], 0
            time.sleep(1)
        blocks = []
        for q in group:
            n += 1
            blocks.append(_block(n, q))
        unit = sec_head + "\n".join(blocks)
        if size + len(unit) > LIMIT and size > 0:
            send_message(CHAT_ID, "\n".join(chunk))
            chunk, size = [], 0
            time.sleep(1)
        chunk.append(unit)
        size += len(unit)
    if len(chunk) > 1:
        send_message(CHAT_ID, "\n".join(chunk))

    facts = []
    for _, group in picked:
        for q in group[:2]:
            facts.append(f"• {q['options'][q['correct']]} — {_ref(q)}")
    revision = ("━━━━━━━━━━━━━━━━\nTODAY'S QUICK REVISION\n\n"
                "5 ज़रूरी तथ्य\n" + "\n".join(facts[:5]) + "\n\n"
                "3 कठिन प्रश्न (कल के quiz में)\n"
                + "\n".join(f"{i}. {q['q'][:90]}" for i, q in enumerate([x for _, g in picked for x in g[2:3]][:3], 1)) + "\n\n"
                "2 ट्रिक\n1. तत्सम भारी/संस्कृत जैसा, तद्भव बोलचाल का हल्का।\n"
                "2. ब्याज में पहले मिश्रधन − मूलधन देखो, सूत्र की ज़रूरत नहीं पड़ती।\n\n"
                "कल का revision प्रश्न: आज के किसी एक गलत हुए प्रश्न का सही उत्तर याद करके आना।")
    send_message(CHAT_ID, revision[:4000])
    log.append({"date": str(date.today()), "slot": "series",
                "sections": [t for t, _ in sections], "questions": n})


def slot_rapid(state, qs):
    """5-minute rapid fire: 5 short polls, wrong-answer questions first."""
    send_message(CHAT_ID, "⚡ *5-MINUTE RAPID FIRE*\n5 sawaal, 5 minute. Pehle wahi jo pehle galat hue the.")
    picked = []
    for uid, wrong in state.get("wrong", {}).items():
        for qid in wrong[-5:]:
            q = next((x for x in qs if x["id"] == qid), None)
            if q and len(q["q"]) <= 200 and all(len(o) <= 60 for o in q["options"]):
                picked.append(q)
    if len(picked) < 5:
        usable = [q for q in pollable(qs) if len(q["q"]) <= 200 and all(len(o) <= 60 for o in q["options"])]
        day = date.today().toordinal()
        start = (day * 11) % max(1, len(usable) - 5)
        for q in usable[start:start + 5]:
            if q not in picked:
                picked.append(q)
    for q in picked[:5]:
        res = send_poll(CHAT_ID, q, anonymous=False, open_period=300)
        if res.get("ok"):
            state.setdefault("polls", {})[res["result"]["poll"]["id"]] = q["id"]
        time.sleep(1)



# ---------------------------------------------------------------- on-demand quiz
SUBJECTS = {
    "hindi": "General Hindi",
    "maths": "Numerical & Mental Ability",
    "gk": "Law, Constitution & GK",
    "reasoning": "Mental Aptitude & Reasoning",
    "moolvidhi": "Law, Constitution & GK",
}
SUBJECT_LABEL = {
    "hindi": "हिंदी", "maths": "Maths", "gk": "GK",
    "reasoning": "Reasoning", "moolvidhi": "मूलविधि / संविधान",
}
NEG_MARK = float(os.environ.get("NEG_MARK", "0.25"))


def send_kb(chat_id, text, rows):
    return api("sendMessage", {"chat_id": chat_id, "text": text,
                               "reply_markup": {"inline_keyboard": rows},
                               "disable_web_page_preview": True})


def answer_cb(cb_id, text=""):
    return api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text})


def subject_pool(qs, sub):
    pool = pollable(qs)
    if sub == "moolvidhi":
        return [q for q in pool if q["section"] == "Law, Constitution & GK"
                and re.search(r"धारा|अनुच्छेद|संविधान|अधिनियम|न्याय|BNS|BNSS|BSA", q["q"])]
    return [q for q in pool if q["section"] == SUBJECTS[sub]]


def next_question(state, qs, uid):
    sess = state.get("session", {}).get(uid)
    if not sess:
        return
    if sess["i"] >= len(sess["ids"]):
        wrong_list = sess.get("wrong_qs", [])
        total = len(sess["ids"])
        lines = [f"🏁 *Quiz khatam — {SUBJECT_LABEL[sess['sub']]}*",
                 f"Score: *{sess['score']:.2f}* / {total}",
                 f"Sahi: {sess['correct']} | Galat: {sess['wrong']} | "
                 + (f"Negative: -{NEG_MARK} per galat" if sess.get("neg", True) else "Negative: nahi")]
        if wrong_list:
            lines.append("\n❌ *Galat sawaal*")
            for qid in wrong_list[:10]:
                q = next((x for x in qs if x["id"] == qid), None)
                if q:
                    lines.append(f"• {q['q'][:90]}\n  Sahi: {q['options'][q['correct']]}  [{_ref(q)}]")
        send_message(sess["chat"], "\n".join(lines)[:4000])
        state["session"].pop(uid, None)
        return
    qid = sess["ids"][sess["i"]]
    q = next((x for x in qs if x["id"] == qid), None)
    if not q:
        sess["i"] += 1
        return next_question(state, qs, uid)
    res = send_poll(sess["chat"], q, anonymous=False, open_period=0,
                    quiz=(sess.get("mode") != "test"))
    if res.get("ok"):
        pid = res["result"]["poll"]["id"]
        state.setdefault("polls", {})[pid] = qid
        state.setdefault("session_polls", {})[pid] = {"uid": uid, "qid": qid}
    sess["i"] += 1


def start_session(state, qs, uid, chat_id, sub, n, neg=True, mode="quiz"):
    pool = subject_pool(qs, sub)
    if len(pool) < n:
        send_message(chat_id, f"Is subject me sirf {len(pool)} sawaal hain, {n} nahi. Chhoti sankhya chuno.")
        return
    day = date.today().toordinal()
    start = (day * 13 + len(pool)) % max(1, len(pool) - n)
    ids = [q["id"] for q in pool[start:start + n]]
    state.setdefault("session", {})[uid] = {
        "sub": sub, "ids": ids, "i": 0, "score": 0.0, "neg": bool(neg), "mode": mode,
        "correct": 0, "wrong": 0, "wrong_qs": [], "chat": chat_id,
    }
    neg_txt = f"galat -{NEG_MARK}" if neg else "negative marking nahi"
    mode_txt = "Test mode: jawab end me" if mode == "test" else "Quiz mode: har sawaal par turant jawab"
    send_message(chat_id, f"▶️ *{SUBJECT_LABEL[sub]}* — {n} sawaal. Apne pace par karo, timer nahi. "
                          f"Sahi +1, {neg_txt}. {mode_txt}.")
    next_question(state, qs, uid)


# ---------------------------------------------------------------- commands
HELP = """*DevSpace UP SI bot*

/quiz — abhi 10 sawaal
/mock — 20 sawaal, 15 minute
/revision — due flashcards (spaced repetition)
/one_liner — ek PYQ fact
/today — aaj ka plan
/progress — mera score aur accuracy
/weak — weak sections
/wrong — mere last 5 galat sawaal
/leaderboard — top 5
/streak — mera streak
/upsi_update — UPPRPB official page
/help — ye list

Sawaal asli UP Police SI 2026 papers se hain (memory-based, official key par cross-check pending). Har poll ke explanation me paper + question number likha hota hai."""


def cmd_text(cmd, user):
    if cmd in ("/start", "/help"):
        return HELP
    if cmd == "/today":
        return ("*Aaj ka plan*\n\n"
                "8:00 AM — 10 sawaal ka quiz\n"
                "1:00 PM — 20 one-liners\n"
                "7:00 PM — 10 sawaal ka quiz\n"
                "9:30 PM — aaj ke saare sawaal, sahi jawab, score\n\n"
                "Beech me /revision se apne due cards kar lo.")
    if cmd == "/upsi_update":
        return ("Official source: UPPRPB — https://uppbpb.gov.in/\n"
                "Sirf isi site ki notification ko sach maano. Main yahan WhatsApp forward "
                "ya kisi news site ki khabar nahi bhejta.")
    if cmd == "/notes":
        return "Sunday ko pura PDF notes aayega (aaj ka build nahi hua, isliye kuch nahi bhej raha)."
    if cmd == "/current_affairs":
        return ("Current affairs digest abhi configure nahi hua hai — main bina verified source ke "
                "news nahi bhejunga. Ye feature pending hai, aur report me pending hi likha jayega.")
    return None


def stats_for(state, user_id):
    uid = str(user_id)
    st = state.get("users", {}).get(uid, {})
    asked = st.get("asked", 0)
    correct = st.get("correct", 0)
    acc = (correct / asked * 100) if asked else 0
    return asked, correct, acc


def leaderboard(state):
    users = state.get("users", {})
    rows = []
    for uid, st in users.items():
        asked = st.get("asked", 0)
        correct = st.get("correct", 0)
        if asked:
            rows.append((correct, asked, uid))
    rows.sort(reverse=True)
    if not rows:
        return "Abhi koi answer record nahi hua. Quiz do, phir leaderboard bharega."
    out = ["🏆 *Leaderboard* (sahi / kul)\n"]
    for i, (c, a, uid) in enumerate(rows[:5], 1):
        name = state.get("names", {}).get(uid, f"user{uid[-4:]}")
        out.append(f"{i}. {name} — {c}/{a}")
    return "\n".join(out)


def handle_update(state, qs, upd):
    if "callback_query" in upd:
        cb = upd["callback_query"]
        data = cb.get("data", "")
        uid = str(cb["from"]["id"])
        chat_id = cb["message"]["chat"]["id"]
        msg_id = cb["message"]["message_id"]
        answer_cb(cb["id"])
        if data.startswith("sub:"):
            sub = data.split(":", 1)[1]
            rows = [[{"text": "10", "callback_data": f"cnt:{sub}:10"},
                     {"text": "20", "callback_data": f"cnt:{sub}:20"}],
                    [{"text": "25", "callback_data": f"cnt:{sub}:25"},
                     {"text": "50", "callback_data": f"cnt:{sub}:50"}]]
            api("editMessageText", {"chat_id": chat_id, "message_id": msg_id,
                                    "text": f"*{SUBJECT_LABEL.get(sub, sub)}* — kitne sawaal?",
                                    "reply_markup": {"inline_keyboard": rows}})
        elif data.startswith("cnt:"):
            _, sub, n = data.split(":")
            rows = [[{"text": "Haan (-0.25 per galat)", "callback_data": f"neg:{sub}:{n}:1"}],
                    [{"text": "Nahi, negative nahi", "callback_data": f"neg:{sub}:{n}:0"}]]
            api("editMessageText", {"chat_id": chat_id, "message_id": msg_id,
                                    "text": f"*{SUBJECT_LABEL.get(sub, sub)}* — {n} sawaal\nNegative marking chahiye?",
                                    "reply_markup": {"inline_keyboard": rows}})
        elif data.startswith("neg:"):
            _, sub, n, neg = data.split(":")
            rows = [[{"text": "Quiz (turant jawab)", "callback_data": f"mode:{sub}:{n}:{neg}:quiz"}],
                    [{"text": "Test (score end me)", "callback_data": f"mode:{sub}:{n}:{neg}:test"}]]
            api("editMessageText", {"chat_id": chat_id, "message_id": msg_id,
                                    "text": f"*{SUBJECT_LABEL.get(sub, sub)}* — {n} sawaal\nKaise karna hai?",
                                    "reply_markup": {"inline_keyboard": rows}})
        elif data.startswith("mode:"):
            _, sub, n, neg, mode = data.split(":")
            start_session(state, qs, uid, chat_id, sub, int(n), neg=(neg == "1"), mode=mode)
        return

    if "poll_answer" in upd:
        pa = upd["poll_answer"]
        pid = pa.get("poll_id")
        qid = state.get("polls", {}).get(pid)
        if not qid:
            return
        uid = str(pa["user"]["id"])
        sess_poll = state.get("session_polls", {}).get(pid)
        if sess_poll and sess_poll["uid"] == uid:
            q = next((x for x in qs if x["id"] == sess_poll["qid"]), None)
            sess = state.get("session", {}).get(uid)
            if q and sess:
                chosen = pa.get("option_ids") or []
                if chosen and chosen[0] == q["correct"]:
                    sess["score"] += 1
                    sess["correct"] += 1
                else:
                    if sess.get("neg", True):
                        sess["score"] -= NEG_MARK
                    sess["wrong"] += 1
                    sess["wrong_qs"].append(q["id"])
                next_question(state, qs, uid)
            return
        chosen = pa.get("option_ids") or []
        q = next((x for x in qs if x["id"] == qid), None)
        if not q or not chosen:
            return
        ok = chosen[0] == q["correct"]
        users = state.setdefault("users", {})
        st = users.setdefault(uid, {})
        st["asked"] = st.get("asked", 0) + 1
        if ok:
            st["correct"] = st.get("correct", 0) + 1
        else:
            wrong = state.setdefault("wrong", {}).setdefault(uid, [])
            wrong.append(qid)
            state["wrong"][uid] = wrong[-50:]
        sec = st.setdefault("sections", {}).setdefault(q["section"], {"asked": 0, "correct": 0})
        sec["asked"] += 1
        if ok:
            sec["correct"] += 1
        boxes = state.setdefault("srs", {}).setdefault(uid, {})
        box = boxes.get(qid, {"box": 0})
        if ok:
            box["box"] = min(5, box.get("box", 0) + 1)
        else:
            box["box"] = 1
        days = SRS_DAYS.get(box["box"], 30)
        box["next"] = (date.today() + timedelta(days=days)).isoformat()
        boxes[qid] = box
        # streak
        today = date.today().isoformat()
        sk = state.setdefault("streak", {}).setdefault(uid, {"last": None, "count": 0})
        if sk.get("last") != today:
            sk["count"] = sk.get("count", 0) + 1
            sk["last"] = today
        return

    msg = upd.get("message")
    if not msg:
        return
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    chat_id = msg["chat"]["id"]
    user = msg.get("from", {})
    uid = str(user.get("id"))
    state.setdefault("names", {})[uid] = user.get("first_name") or user.get("username") or uid
    cmd = text.split()[0].split("@")[0].lower()

    if cmd == "/start":
        rows = [[{"text": "हिंदी", "callback_data": "sub:hindi"},
                 {"text": "Maths", "callback_data": "sub:maths"}],
                [{"text": "GK", "callback_data": "sub:gk"},
                 {"text": "Reasoning", "callback_data": "sub:reasoning"}],
                [{"text": "मूलविधि / संविधान", "callback_data": "sub:moolvidhi"}]]
        send_kb(chat_id, "📚 *Quiz setup*\n\nSubject chuno, phir sawaalon ki sankhya:", rows)
        return

    plain = cmd_text(cmd, user)
    if plain:
        send_message(chat_id, plain)
        return

    if cmd == "/progress":
        asked, correct, acc = stats_for(state, uid)
        send_message(chat_id, f"📊 Aapka score: {correct}/{asked} ({acc:.0f}%)\n"
                              f"Streak: {state.get('streak', {}).get(uid, {}).get('count', 0)} din\n"
                              f"Due revision cards: {len(srs_due(state, uid))}")
    elif cmd == "/weak":
        secs = state.get("users", {}).get(uid, {}).get("sections", {})
        rows = [(s, v["correct"] / v["asked"]) for s, v in secs.items() if v["asked"] >= 3]
        rows.sort(key=lambda r: r[1])
        if not rows:
            send_message(chat_id, "Abhi itna data nahi hai. Kam se kam 3 sawaal per section chahiye.")
        else:
            txt = "🔎 *Weak sections*\n" + "\n".join(f"• {s}: {a*100:.0f}%" for s, a in rows[:3])
            send_message(chat_id, txt)
    elif cmd == "/wrong":
        wrong = state.get("wrong", {}).get(uid, [])[-5:]
        if not wrong:
            send_message(chat_id, "Koi galat sawaal record nahi hai. 👌")
        else:
            lines = ["❌ *Aapke last galat sawaal*"]
            for qid in wrong:
                q = next((x for x in qs if x["id"] == qid), None)
                if q:
                    lines.append(f"• {q['q'][:100]}\n  Sahi: {q['options'][q['correct']]}  [{q['paper']}, Q{q['qno']}]")
            send_message(chat_id, "\n".join(lines)[:4000])
    elif cmd == "/leaderboard":
        send_message(chat_id, leaderboard(state))
    elif cmd == "/streak":
        sk = state.get("streak", {}).get(uid, {})
        send_message(chat_id, f"🔥 Streak: {sk.get('count', 0)} din (aakhri: {sk.get('last') or 'kabhi nahi'})")
    elif cmd == "/one_liner":
        usable = pollable(qs)
        q = usable[date.today().toordinal() % len(usable)]
        send_message(chat_id, f"📌 {q['q'][:150]}\n➡️ *{q['options'][q['correct']]}*\n[{q['paper']}, Q{q['qno']}]")
    elif cmd in ("/quiz", "/mock"):
        # Posting a burst of polls is restricted to private chat or an allow-listed admin,
        # so a group member cannot spam the group with quizzes.
        chat_type = msg["chat"].get("type")
        if chat_type != "private" and uid not in ADMIN_IDS:
            send_message(chat_id, "Quiz group me nahi, mujhe private me /quiz bhejo — warna group spam ho jayega.")
            return
        n = 10 if cmd == "/quiz" else 20
        period = 900 if cmd == "/quiz" else 1200
        if cmd == "/mock":
            send_message(chat_id, "⏱ Mock shuru — 20 sawaal, 15 minute. Har sawaal ka jawab do.")
        post_quiz(state, qs, chat_id, n, anonymous=False, open_period=period)
    elif cmd == "/revision":
        due = srs_due(state, uid)[:5]
        if not due:
            send_message(chat_id, "Aaj koi revision card due nahi hai. ✅")
        else:
            for qid in due:
                q = next((x for x in qs if x["id"] == qid), None)
                if q:
                    res = send_poll(chat_id, q, anonymous=False, open_period=600)
                    if res.get("ok"):
                        state.setdefault("polls", {})[res["result"]["poll"]["id"]] = qid
                    time.sleep(1)
    else:
        send_message(chat_id, "Ye command nahi pata. /help dekh lo.")


def run_poll(state, qs):
    offset = state.get("offset", 0)
    res = api("getUpdates", params={"offset": offset, "timeout": 0, "limit": 100,
                                    "allowed_updates": '["message","poll_answer"]'})
    if not res.get("ok"):
        log("getUpdates failed:", res.get("description"))
        return
    for upd in res.get("result", []):
        state["offset"] = max(state.get("offset", 0), upd["update_id"] + 1)
        try:
            handle_update(state, qs, upd)
        except Exception as exc:  # noqa: BLE001
            log("update error", upd.get("update_id"), exc)


def wait_until(target_hhmm):
    """Sleep until the given UTC HH:MM today (cron fires a few minutes early)."""
    now = datetime.now(timezone.utc)
    hh, mm = [int(x) for x in target_hhmm.split(":")]
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    delta = (target - now).total_seconds()
    if 0 < delta <= 1800:
        log(f"waiting {delta/60:.1f} min until {target.isoformat()}")
        time.sleep(delta)
    elif delta < -1800:
        log("run is very late, posting anyway")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MODE", "slot")
    slot = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("SLOT", "")
    state = load_state()
    qs = load_questions()

    wait = os.environ.get("WAIT_UNTIL", "").strip()
    if wait and mode != "poll":
        wait_until(wait)

    if mode == "poll":
        run_poll(state, qs)
    elif slot == "morning":
        slot_morning(state, qs)
    elif slot == "night":
        slot_night(state, qs)
    elif slot == "oneliners":
        slot_oneliners(state, qs)
    elif slot == "rapid":
        slot_rapid(state, qs)
    else:
        log("nothing to do for", mode, slot)
        return 0

    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
