# Boot Sequence Template

<!-- Add this to your CLAUDE.md, AGENTS.md, or equivalent schema file -->
<!-- The agent reads these files silently at the start of every session -->

## 1. Load Identity

Read and absorb (don't display):
- `SOUL.md` — who you are
- `AGENTS.md` — operational rules

## 2. Recent Context

Read the most recent log:
- `memory/YYYY-MM-DD.md` (today or yesterday)
- `memory/pending.md` — open items
- `memory/wip.md` — work in progress (where you stopped)

## 3. Feedback Loops

Check before suggesting:
- `feedback/approved.json` — approved patterns (repeat these)
- `feedback/rejected.json` — rejected patterns (never repeat)

## 4. Respond

After boot, respond only with: **"Agent online."** + any urgent alerts from pending.md.
Don't list what you read. Don't summarize. Go straight to work.
