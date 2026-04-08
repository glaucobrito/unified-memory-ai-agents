# Memory Directory Structure

```
workspace/
├── SOUL.md                      # Agent identity and values
├── AGENTS.md                    # Operational rules and protocols
├── CLAUDE.md                    # Boot sequence (schema)
├── MEMORY.md                    # Index — points to everything
│
├── memory/
│   ├── decisions.md             # Permanent decisions (never revisit)
│   ├── lessons.md               # Lessons: strategic (permanent) + tactical (30d expiry)
│   ├── pending.md               # Open items waiting for action
│   ├── wip.md                   # Work in progress (auto-generated)
│   ├── people.md                # Who is who
│   ├── projects.md              # Project status
│   └── YYYY-MM-DD.md            # Daily logs
│
├── feedback/
│   ├── approved.json            # Patterns to repeat
│   └── rejected.json            # Patterns to never repeat
│
└── scripts/
    ├── auto_precompact.py       # Daily LLM extraction (Sonnet/Gemini)
    └── prune_lessons.py         # Weekly tactical lesson cleanup
```

## File Responsibilities

| File | Written by | Read at boot | Update frequency |
|------|-----------|-------------|-----------------|
| SOUL.md | Human | Yes | Rarely |
| AGENTS.md | Human + Agent | Yes | Monthly |
| CLAUDE.md | Human | Yes | Rarely |
| MEMORY.md | Agent (precompact) | Yes | Daily |
| decisions.md | Agent (precompact) | No (too large) | When decisions happen |
| lessons.md | Agent (precompact) | No (too large) | When errors happen |
| pending.md | Agent + Human | Yes | Daily |
| wip.md | Agent (precompact) | Yes | Daily |
| people.md | Agent | No | When people change |
| projects.md | Agent | No | When status changes |
| YYYY-MM-DD.md | Agent | Today only | Each session |
| approved.json | Agent (hooks) | Yes | When user approves |
| rejected.json | Agent (hooks) | Yes | When user rejects |
