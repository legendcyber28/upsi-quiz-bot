# UP SI quiz bot (DevSpace UP SI)

Telegram bot that runs the daily UP Police SI preparation content in the DevSpace UP SI group.
Runs entirely on GitHub Actions; state is committed back to the repo, so there is no server.

## What it does

| Slot (IST) | Content |
|---|---|
| 08:00 | Morning target message + 10 native quiz polls (mixed subjects) |
| 13:25 | Daily PYQ series: subject-wise sections, per-question blocks, quick revision footer |
| 19:00 | Night quiz: 10 native quiz polls (different set) |
| every 5 min | Command poller: reads /commands, records poll answers, updates streaks and SRS |

Commands: /help /quiz /mock /revision /one_liner /today /progress /weak /wrong /leaderboard /streak /upsi_update

## Data

- `questions.json` — 629 questions extracted from the four UP Police SI 2026 papers (14 Mar S1/S2, 15 Mar S1/S2): paper, section, question number, options, correct index, explanation, per-question source URL.
- `verification_14mar_s1.json` — cross-check of the 14 Mar S1 paper against a second source (utpaper.in vs examabhyas.in): per-question status `two-source-agree` / `conflict` / `unmatched`.
- `state.json` — created at runtime: poll id → question map, per-user scores, streaks, wrong answers, spaced-repetition boxes, command offset.

These papers are **memory-based** (candidate-recall), not an official UPPRPB answer key. Anything with a single source or a conflict is labelled as such and is not presented as verified.

## Notes

- Secrets `BOT_TOKEN` and `CHAT_ID` live in repo secrets, never in code.
- The scheduled slots are commented out in `.github/workflows/bot.yml` until the content format is approved.
