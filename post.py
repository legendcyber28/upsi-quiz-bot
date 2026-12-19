#!/usr/bin/env python3
"""Post the daily UP SI Hindi quiz poll to a Telegram group.

Runs from GitHub Actions on a schedule (03:00 UTC = 08:30 IST, 16:30 UTC = 22:00 IST).
Cron fires ~15 minutes early; this script waits until the exact target minute,
then sends a native Telegram quiz poll (tap an option, bot marks it right/wrong).

Env:
  BOT_TOKEN       bot token (repo secret)
  CHAT_ID         target group id (repo secret)
  SLOT            morning | night | auto (default auto, by UTC hour)
  FORCE_NOW       1 = post immediately, no waiting (test runs)
  POLLS_PER_SLOT  how many polls to post in this slot (default 1)
  OPEN_PERIOD     seconds after which the poll closes (default 600)
"""
import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timezone

TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
SLOT = os.environ.get("SLOT", "auto").strip().lower()
FORCE_NOW = os.environ.get("FORCE_NOW", "0") == "1"
POLLS = int(os.environ.get("POLLS_PER_SLOT", "1"))
OPEN_PERIOD = int(os.environ.get("OPEN_PERIOD", "600"))

TARGETS = {"morning": (3, 0), "night": (16, 30)}  # UTC


def log(*a):
    print(*a, flush=True)


def send_poll(question):
    payload = {
        "chat_id": CHAT_ID,
        "question": question["q"],
        "options": question["options"],
        "type": "quiz",
        "correct_option_id": question["correct"],
        "is_anonymous": True,
        "open_period": OPEN_PERIOD,
    }
    if question.get("explanation"):
        payload["explanation"] = question["explanation"]
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/sendPoll",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    slot = SLOT
    if slot not in TARGETS:
        slot = "morning" if datetime.now(timezone.utc).hour < 12 else "night"

    now = datetime.now(timezone.utc)
    hh, mm = TARGETS[slot]
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)

    if not FORCE_NOW:
        wait = (target - now).total_seconds()
        if wait > 0:
            if wait > 3600:
                log(f"Run is {wait/60:.0f} min early, too early to wait; exiting")
                return 0
            log(f"Waiting {wait/60:.1f} min until {target.isoformat()} ({slot})")
            time.sleep(wait)
        elif -wait > 3600:
            log(f"Run is {-wait/60:.0f} min late, skipping today's {slot} quiz")
            return 0

    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "quiz_bank.json"), encoding="utf-8") as fh:
        bank = json.load(fh)

    day = (datetime.now(timezone.utc).date() - date(2026, 1, 1)).days
    base = day * 2 + (0 if slot == "morning" else 1)

    sent = []
    for i in range(POLLS):
        item = bank[(base + i) % len(bank)]
        try:
            res = send_poll(item)
        except Exception as exc:  # noqa: BLE001 - report and fail the job
            log("sendPoll failed:", exc)
            return 1
        ok = res.get("ok")
        log(f"[{slot}] {item['q'][:60]} -> ok={ok} id={res.get('result', {}).get('message_id')}")
        if not ok:
            log("Telegram said:", res.get("description"))
            return 1
        sent.append(res["result"]["message_id"])
        time.sleep(2)

    log("posted:", sent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
