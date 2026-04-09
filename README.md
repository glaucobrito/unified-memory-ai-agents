# Building a Unified Memory System for AI Agents in Production

> A 3-layer memory architecture that bridges OpenClaw and Claude Code into a single brain — with real numbers from 33 days of production use.

## The Problem

Most AI agent setups have a memory problem: they either forget everything between sessions (stateless) or accumulate noise until the context window overflows. RAG helps with retrieval but doesn't build understanding — the LLM rediscovers knowledge from scratch on every query.

[Karpathy's LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) proposes a compelling alternative: a persistent, compounding wiki maintained by the LLM. Great idea — but designed for a researcher browsing Obsidian. We needed something for an **operational AI agent** managing real business processes across two platforms (OpenClaw + Claude Code).

This document describes the pattern, what worked, what didn't, and the decisions behind each choice.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                    TWO ENTRY POINTS                      │
│                                                          │
│   OpenClaw (Telegram)          Claude Code (VS Code)     │
│         │                              │                 │
│         ▼                              ▼                 │
│   JSONL transcriptions          claude-mem plugin         │
│         │                        (auto-capture)          │
│         ▼                              │                 │
│   Bridge (cron */30)                   │                 │
│         │                              │                 │
│         └──────────┐    ┌──────────────┘                 │
│                    ▼    ▼                                │
│              ┌──────────────┐                            │
│              │  Capture DB   │  Layer 1: Subconscious     │
│              │  SQLite + DB  │  Auto-captured observations│
│              │  ChromaDB     │  Vector search              │
│              └──────┬───────┘                            │
│                     │                                    │
│              auto-precompact (LLM, daily)                 │
│                     │                                    │
│              ┌──────▼───────┐                            │
│              │ Workspace MD  │  Layer 2: Conscious        │
│              │ decisions.md  │  Curated, structured        │
│              │ lessons.md    │  Read at boot               │
│              │ pending.md    │                            │
│              │ wip.md        │                            │
│              └──────┬───────┘                            │
│                     │                                    │
│              ┌──────▼───────┐                            │
│              │  Auto-memory  │  Layer 3: Persistent       │
│              │  .md files    │  Cross-session identity     │
│              │  (CC native)  │                            │
│              └──────────────┘                            │
│                                                          │
│              ┌──────────────┐                            │
│              │ Schema files  │  How to operate             │
│              │ SOUL.md       │  Who I am                   │
│              │ AGENTS.md     │  Rules & protocols          │
│              │ CLAUDE.md     │  Boot sequence              │
│              └──────────────┘                            │
└─────────────────────────────────────────────────────────┘
```

## The Three Layers

### Layer 1: Subconscious (Automatic Capture)

**What:** Automatic capture of everything that happens in every session. No manual intervention.

**How:** A memory plugin hooks into tool calls and extracts observations — structured summaries of what happened, what was decided, what changed. These go into a SQLite database and can be indexed in ChromaDB for vector search.

**Bridge:** If you use OpenClaw and Claude Code together, sessions happen on different platforms. A Python bridge detects new OpenClaw sessions from JSONL transcriptions and inserts raw observations into the same database. It doesn't extract or interpret — it just ingests. The actual intelligence happens downstream: the auto-precompact processes all observations together and extracts decisions, lessons, and WIP with full context. The bridge is a cheap, fast pipeline (zero tokens, runs every 30 minutes), while the LLM does the heavy lifting once a day.

**Our numbers after 33 days:**
- 1,493 observations captured automatically
- 46 MB of vector embeddings
- 4 projects tracked across both platforms

**Note on OpenClaw's memory slot:** OpenClaw has an exclusive memory slot — only one memory plugin can run at a time. We use [claude-mem](https://github.com/thedotmack/claude-mem) because OpenClaw's built-in memory-core had silent embedding failures (Gemini API key wasn't loading into the process environment). The architecture works with either plugin — the rest of the system is independent of which capture layer you use.

### Layer 2: Conscious (Workspace Markdown)

**What:** Curated, structured files that both OpenClaw and Claude Code read at boot. This is the shared brain.

| File | Purpose |
|------|---------|
| `MEMORY.md` | Index — points to everything else |
| `memory/decisions.md` | Permanent decisions — never revisit |
| `memory/lessons.md` | Lessons learned (strategic + tactical) |
| `memory/pending.md` | Open items waiting for action |
| `memory/wip.md` | Work in progress — where you stopped |
| `memory/people.md` | Who is who |
| `memory/projects.md` | Project status |
| `memory/YYYY-MM-DD.md` | Daily logs |
| `feedback/approved.json` | Patterns to repeat |
| `feedback/rejected.json` | Patterns to never repeat |

**Key insight:** These files sit on disk in the OpenClaw workspace. Both platforms read the same files. One source of truth, two consumers.

### Layer 3: Persistent (Claude Code Auto-Memory)

**What:** Claude Code's native memory system — markdown files with YAML frontmatter that persist across conversations.

| Type | Purpose |
|------|---------|
| user | Who the user is, preferences, profile |
| feedback | Behavioral rules from corrections and confirmations |
| project | Active project context and status |
| reference | Where to find things (infra, services, external systems) |

**Key insight:** This layer stores *how to behave*, not *what happened*. It tells future sessions things like "this user prefers short responses" or "always backtest before deploying scoring changes."

## Automated Processes

### Auto-Precompact (Daily)

The most important automation. Runs once a day and extracts structured knowledge from raw observations.

**What it does:**
1. Reads recent observations from the capture database (both Claude Code AND OpenClaw sessions)
2. Reads today's daily log and current state of decisions/lessons/pending
3. Asks an LLM to extract: decisions, lessons, resolved items, new pending items, work in progress
4. Writes results to the appropriate files with deduplication

**What it extracts:**

| Field | Max per run | Filter |
|-------|-------------|--------|
| Decisions | 2 | Must be permanent ("always do X"). Most sessions have 0. |
| Lessons | 3 | Must be an error that cost time. Not things that worked. |
| Pending new | 3 | Must not exist already. Key-phrase dedup. |
| Pending resolved | unlimited | Exact text match against existing items. |
| Work in progress | 3 | Tasks started but not finished. Preserves continuity. |
| Feedback | unlimited | Only explicit user approval. |

**Important: Anthropic blocks OAuth proxying.** You cannot route subscription credentials through a gateway or proxy to access the Anthropic API. You have two options for the consolidation LLM:

1. **`claude --print -p`** — the official Claude Code CLI. Uses your subscription directly. Zero extra cost. This is what we use.
2. **Anthropic API key** — pay-per-token. Required if you don't have Claude Code installed or want to call from pure scripts without the CLI.

Gemini Flash (free tier) works as a fallback but produces lower quality extractions.

### Prune Lessons (Weekly)

Tactical lessons (marked with ⏳) expire after 30 days. Strategic lessons (marked with 🔒) are permanent. The pruner also removes tactical lessons that duplicate strategic ones (60% word overlap threshold).

### Memory Health Check (Weekly)

A governance script that detects inconsistencies without fixing them — it reports, you decide:

- **Contradictions** — `MEMORY.md` says a project is 🟢 operational while `pending.md` says it has 0% execution
- **Duplicate decisions** — two decisions with >70% word overlap (signals over-extraction)
- **Stale pending items** — items sitting in pending.md for >14 days without update
- **Missing L1 index** — large files (>10KB) without a summary index at the top
- **Stale WIP** — `wip.md` not updated in >48h
- **Unbounded growth** — lessons.md exceeding 100KB

Output goes to `memory/health.md`. Zero tokens — pure Python text analysis.

### Bridge (Every 30 minutes)

Detects new OpenClaw Telegram sessions and ingests raw observations into the capture database. No interpretation — just pipeline. The precompact handles the smart extraction downstream. Zero LLM tokens.

## Progressive Memory (L0/L1/L2)

Inspired by [AI-Context-OS](https://github.com/alexdcd/AI-Context-OS), we use depth levels to control how much memory loads at boot:

- **L0** — `MEMORY.md` index. Always loaded. Points to everything. (~85 lines)
- **L1** — Summary index at the top of large files (`decisions.md`, `lessons.md`). Lists the 15 most recent titles. Loaded at boot so the agent knows *what it knows* without loading full content. (~20 lines each)
- **L2** — Full content below the L1 block. Loaded on demand via grep or vector search.

The auto-precompact regenerates L1 indexes automatically when it adds new decisions or lessons.

**Before:** Boot either loaded 131 KB of decisions+lessons (slow) or skipped them entirely (blind).
**After:** Boot loads ~40 lines of L1 summaries and knows all 73 decisions and 58 lessons exist. Drills into L2 only when needed.

## Boot Sequence

Every session starts by reading (in order):
1. `SOUL.md` — agent identity and values
2. `AGENTS.md` — operational rules
3. `MEMORY.md` — index of everything
4. `memory/YYYY-MM-DD.md` — today's log
5. `memory/pending.md` — open items
6. `memory/wip.md` — where we left off
7. `feedback/approved.json` — patterns to repeat
8. `feedback/rejected.json` — patterns to avoid

**Token budget:** ~8-10K tokens. We reduced this from ~20K by moving historical data out of MEMORY.md into separate archive files.

## Work in Progress: The Missing Piece

The insight came from comparing [Karpathy's LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) with [OriginMind's Creative DNA critique](https://gist.github.com/glOriginMind/c0ff513607f66935604dcffab1fc665a).

Karpathy says: good query answers should be filed back into the wiki.
OriginMind says: systems should preserve momentum, not just artifacts.

Both point to the same gap: **what happens between sessions?**

Most memory systems capture what was *decided* and what was *learned*, but not what was *in progress*. Every new session starts from zero conceptual state.

The fix: `wip.md` — a file that the auto-precompact overwrites each run with whatever was being worked on but not finished. The next session reads it at boot and knows exactly where to pick up.

```markdown
# Work in Progress
*Updated: 2026-04-08 18:31 UTC — generated by auto-precompact*

## Database migration — integration tests pending
- **Status:** Migration applied, service running, test list incomplete
- **Next step:** Run integration tests against staging
- **Context:** migration file, service endpoint, test script path
```

## Decisions and Trade-offs

### What we chose NOT to do

| Idea | Why we rejected it |
|------|-------------------|
| **Obsidian as UI** | The primary consumer of memory is the LLM, not the human. No one clicks wiki links in an LLM-first workflow. |
| **Cross-referencing between files** | Vector search does semantic cross-referencing on demand. Explicit `[[links]]` in markdown would be written but never read. |
| **Vector search in boot** | Boot runs before knowing what the user wants. Injecting random observations adds noise, not value. Vector search serves on-demand queries. |
| **Entity pages (one per person/system)** | Doesn't scale for large operations. A single `people.md` file is enough. |
| **LLM-powered dreaming** | OpenClaw's built-in dreaming ran 3 cycles, promoted 0 insights. Auto-precompact does better extraction. Dreaming delegated back to OpenClaw. |
| **Flashcards (SM-2)** | Built 453 cards. Nobody reviewed them. The knowledge already exists in decisions.md and lessons.md. Archived. |

### What we chose TO do

| Decision | Why |
|----------|-----|
| **`claude --print` over API keys** | Official client, uses subscription, zero extra cost. Anthropic blocks OAuth proxying — `claude --print` is the only zero-cost path. Alternative: API key (paid). |
| **Bash wrappers over LLM for crons** | 19 of 20 crons are deterministic. Zero tokens, guaranteed execution. Only the precompact needs an LLM. |
| **Single pending.md** | We had two files diverging silently. One source of truth, no symlinks. |
| **Tactical lessons expire** | lessons.md grows without bounds. Tactical items auto-prune after 30 days. Strategic items are permanent. |
| **Include OpenClaw observations** | Users make decisions in Telegram too. Filtering them out means losing context. |

## Numbers After 33 Days

| Metric | Value |
|--------|-------|
| Total observations | 1,493 |
| Permanent decisions | 39 |
| Lessons learned | 64 (39 strategic + 25 tactical) |
| Daily logs | 39 files |
| Auto-memory files | 16 |
| Vector embeddings | 46 MB |
| Boot tokens | ~8-10K |
| Crons running | 20 (1 uses LLM) |
| Cost of memory system | $0 (subscription + Gemini free tier) |

## How to Replicate

The architecture is platform-agnostic. You need:

1. **A capture layer** — claude-mem, OpenClaw memory-core, or any system that records session observations
2. **A consolidation process** — runs daily with an LLM. Use `claude --print` (subscription, zero cost) or an API key (pay-per-token). Anthropic blocks OAuth proxying, so you can't route subscription credentials through a gateway.
3. **Structured markdown files** — decisions, lessons, pending, WIP
4. **A boot sequence** — CLAUDE.md or equivalent that tells the agent what to read on startup
5. **A feedback loop** — approved.json/rejected.json so the system learns from corrections

The key principle: **the LLM is the primary consumer of memory, not the human.** Design for machine reading (structured, deduplicated, minimal), not human browsing (interlinked, visual, explorable).

## What's Next

1. **Monitor WIP quality** — validate over 5-10 sessions that the LLM correctly identifies in-progress vs completed work
2. **Lint for contradictions** — detect when different files describe conflicting states
3. **Query → file back** — when the agent synthesizes a good answer, save it as a wiki page (Karpathy's insight)
4. **Migrate to local embeddings** — remove dependency on external embedding APIs

---

*Built with [OpenClaw](https://openclaw.ai) + [Claude Code](https://claude.ai/code) + [claude-mem](https://github.com/thedotmack/claude-mem). Running in production since March 2026.*
