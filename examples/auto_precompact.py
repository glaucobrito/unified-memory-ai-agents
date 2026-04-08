#!/usr/bin/env python3
"""
auto_precompact.py — Extração automática de contexto pré-compactação

Substitui o /nina-pre-compact manual. Lê observations do claude-mem.db
+ log diário + pending.md, e usa LLM pra extrair:
  - Decisões permanentes → decisions.md
  - Lições aprendidas → lessons.md
  - Pendências novas/resolvidas → pending.md
  - Log diário → memory/YYYY-MM-DD.md
  - Feedback → feedback/approved.json / rejected.json
  - Atualização MEMORY.md

Pode rodar:
  - Standalone: python3 auto_precompact.py
  - Integrado no dreaming.py como Phase 4
  - Via cron junto com dreaming (23h BRT)

Providers: claude --print (subscription, melhor qualidade) → Gemini Flash (fallback grátis)
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

# --- Config (adjust these paths to your setup) ---
WORKSPACE = Path(os.path.expanduser("~/.openclaw/workspace"))
MEMORY_DIR = WORKSPACE / "memory"
CONTEXT_DIR = MEMORY_DIR / "context"
CLAUDE_MEM_DB = Path(os.path.expanduser("~/.claude-mem/claude-mem.db"))
ENV_FILE = WORKSPACE / ".env"

DECISIONS_MD = CONTEXT_DIR / "decisions.md"
LESSONS_MD = CONTEXT_DIR / "lessons.md"
PENDING_MD = MEMORY_DIR / "pending.md"
MEMORY_MD = WORKSPACE / "MEMORY.md"
FEEDBACK_APPROVED = WORKSPACE / "feedback" / "approved.json"

TODAY = datetime.now().strftime("%Y-%m-%d")
NOW_UTC = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
NOW_BRT = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%H:%M BRT")

# --- Gemini API ---
def load_gemini_key():
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().split("\n"):
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("GEMINI_API_KEY", "")


GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
CLAUDE_CMD = shutil.which("claude")


def llm_generate(prompt, max_tokens=8192):
    """Call LLM with provider chain: claude --print (subscription) → Gemini fallback."""
    # 1. Try claude --print first (official client, subscription, best quality)
    if CLAUDE_CMD:
        result = _claude_call(prompt)
        if result is not None:
            return result
        log("  claude --print failed, falling back to Gemini...")
    else:
        log("  claude CLI not found, skipping to Gemini...")

    # 2. Fallback to Gemini (free tier)
    key = load_gemini_key()
    if not key:
        log("  No GEMINI_API_KEY, all providers failed")
        return None

    for model in GEMINI_MODELS:
        result = _gemini_call(key, model, prompt, max_tokens)
        if result is not None:
            return result
        log(f"  Model {model} failed, trying next...")

    log("  All providers failed")
    return None


def _claude_call(prompt):
    """Call claude --print -p (official client, uses subscription)."""
    system_prefix = "Responda APENAS em JSON válido. Sem markdown, sem texto extra, sem ```\n\n"
    full_prompt = system_prefix + prompt

    try:
        result = subprocess.run(
            [CLAUDE_CMD, "--print", "-p", full_prompt, "--model", "claude-sonnet-4-6"],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode == 0 and result.stdout.strip():
            log(f"  claude --print (Sonnet/subscription): OK")
            return result.stdout.strip()
        else:
            stderr = result.stderr.strip()[:200] if result.stderr else "no stderr"
            log(f"  claude --print failed: rc={result.returncode}, {stderr}")
            return None
    except subprocess.TimeoutExpired:
        log("  claude --print timeout (180s)")
        return None
    except Exception as e:
        log(f"  claude --print error: {e}")
        return None


def _gemini_call(key, model, prompt, max_tokens):
    """Fallback: Gemini API call with retry."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )

    import time
    for attempt in range(3):
        try:
            resp = urllib.request.urlopen(req, timeout=60)
            data = json.loads(resp.read())
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            usage = data.get("usageMetadata", {})
            tokens_in = usage.get("promptTokenCount", 0)
            tokens_out = usage.get("candidatesTokenCount", 0)
            log(f"  Gemini ({model}): {tokens_in} in / {tokens_out} out tokens")
            return text
        except Exception as e:
            if "503" in str(e) and attempt < 2:
                log(f"  Gemini 503, retry {attempt+1}/3...")
                time.sleep(3 * (attempt + 1))
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                continue
            log(f"  Gemini error: {e}")
            return None


def log(msg):
    print(f"[precompact] {msg}")


# --- Data collection ---
def get_recent_observations(hours=12):
    """Get observations from claude-mem.db from the last N hours.
    Filter out bridge-imported observations (low quality) and focus on
    Claude Code observations (high quality, LLM-extracted)."""
    if not CLAUDE_MEM_DB.exists():
        return []

    cutoff = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp() * 1000)

    conn = sqlite3.connect(str(CLAUDE_MEM_DB))
    c = conn.cursor()
    c.execute("""
        SELECT type, title, subtitle, narrative, created_at
        FROM observations
        WHERE created_at_epoch > ?
        ORDER BY created_at_epoch DESC
        LIMIT 80
    """, (cutoff,))

    observations = []
    for r in c.fetchall():
        title = r[1] or ""
        # Skip observations that are just tool call descriptions (noise)
        if len(title) < 15:
            continue
        observations.append({
            "type": r[0],
            "title": title,
            "subtitle": r[2] or "",
            "narrative": "",  # Skip narrative to save tokens — title+subtitle are enough
            "created_at": r[4] or "",
        })
    conn.close()
    return observations


def get_today_log():
    """Get today's daily log if it exists."""
    log_file = MEMORY_DIR / f"{TODAY}.md"
    if log_file.exists():
        return log_file.read_text(encoding="utf-8", errors="replace")[:3000]
    return ""


def get_current_pending():
    """Get current pending.md content."""
    if PENDING_MD.exists():
        return PENDING_MD.read_text(encoding="utf-8", errors="replace")[:2000]
    return ""


def get_current_decisions_tail():
    """Get recent decisions to prevent duplicates."""
    if DECISIONS_MD.exists():
        content = DECISIONS_MD.read_text(encoding="utf-8", errors="replace")
        # Extract all ### titles for dedup
        titles = re.findall(r'^### (.+)', content, re.MULTILINE)
        return "\n".join(f"- {t}" for t in titles[-20:])
    return ""


def get_current_lessons_tail():
    """Get recent lesson titles to prevent duplicates."""
    if LESSONS_MD.exists():
        content = LESSONS_MD.read_text(encoding="utf-8", errors="replace")
        titles = re.findall(r'^### .+ \[.+\] (.+)', content, re.MULTILINE)
        return "\n".join(f"- {t}" for t in titles[-20:])
    return ""


def get_pending_items():
    """Extract individual pending items as a clean list."""
    if not PENDING_MD.exists():
        return ""
    content = PENDING_MD.read_text(encoding="utf-8", errors="replace")
    items = []
    for line in content.split("\n"):
        line = line.strip()
        if line.startswith("- ") and "~~" not in line:
            clean = re.sub(r'^\- \*\*', '- ', line)
            clean = re.sub(r'\*\*', '', clean)
            items.append(clean[:150])
    return "\n".join(items)


# --- Extraction ---
def extract_all(observations, today_log, pending_items, existing_decisions, existing_lessons):
    """Use Gemini to extract structured data from session observations."""

    obs_text = "\n".join([
        f"[{o['type']}] {o['title']}"
        + (f" — {o['subtitle']}" if o['subtitle'] else "")
        for o in observations[:60]
    ])

    prompt = f"""Analise as observations de uma sessão de trabalho. Extraia APENAS informações NOVAS.

OBSERVATIONS:
{obs_text}

LOG DO DIA:
{today_log[:1000]}

JÁ REGISTRADOS (NÃO DUPLICAR):
Decisões: {existing_decisions}
Lições: {existing_lessons}
Pendências: {pending_items}

Responda em JSON puro (sem ``` nem texto extra):

{{"decisions":[],"lessons":[],"pending_resolved":[],"pending_new":[],"feedback_approved":[],"work_in_progress":[],"session_summary":"","systems_changed":[]}}

DEFINIÇÕES:
- decisions: Escolha PERMANENTE confirmada pelo dono ("vamos sempre usar X", "nunca mais fazer Y"). NÃO confundir com ação ("criou X", "corrigiu Y"). Máximo 2 por sessão. A maioria das sessões tem 0. Formato: {{"title":"","decision":"","cause":"","impact":""}}
- lessons: ERRO/BUG que custou tempo e que se eu esquecer, vou repetir. NÃO incluir coisas que funcionaram normalmente. Máximo 3. Formato: {{"title":"","type":"strategic","what_happened":"","rule":"começar com verbo","fix":"ou null"}}
- pending_resolved: Copiar EXATAMENTE o texto da pendência existente que foi resolvida.
- pending_new: Itens NOVOS que NÃO existem na lista acima. Se já existe algo parecido, NÃO duplicar. Máximo 3. NÃO incluir observações sobre o próprio processo de extração/memória. Formato: {{"text":"","urgency":"high|medium|low"}}
- feedback_approved: Só se houve aprovação EXPLÍCITA. Formato: {{"context":"","reason":"","tags":[]}}
- work_in_progress: Tarefas que estavam SENDO FEITAS mas NÃO foram concluídas na sessão. O objetivo é preservar continuidade — a próxima sessão deve saber ONDE PAROU. Máximo 3. Formato: {{"task":"o que estava fazendo","status":"onde parou","next_step":"próximo passo concreto","context":"arquivos/dados relevantes"}}
- session_summary: 3-5 bullets com verbos de ação.
- systems_changed: {{"system":"","status":"🟢|🟡|🔴","note":""}}

Se não tem nada novo pra um campo, retorne []. Zero é melhor que inventar.
"""

    result = llm_generate(prompt, max_tokens=8192)
    if not result:
        return None

    # Parse JSON — handle potential markdown wrapping
    result = result.strip()
    if result.startswith("```"):
        result = re.sub(r'^```\w*\n?', '', result)
        result = re.sub(r'\n?```$', '', result)

    try:
        return json.loads(result)
    except json.JSONDecodeError as e:
        log(f"  JSON parse error: {e}")
        log(f"  Raw response: {result[:300]}")
        return None


# --- Writers ---
def write_decisions(decisions):
    if not decisions:
        return 0
    content = DECISIONS_MD.read_text(encoding="utf-8") if DECISIONS_MD.exists() else ""

    # Dedup: skip decisions whose title already exists
    existing_titles = set(t.split("(")[0].lower().strip() for t in re.findall(r'^### (.+)', content, re.MULTILINE))
    decisions = [d for d in decisions if d.get("title", "").lower().strip() not in existing_titles]
    if not decisions:
        log("  All decisions already exist, skipping")
        return 0

    # Find insertion point (after the --- separator following the header)
    addition = f"\n## {TODAY} (auto-precompact)\n\n"
    for d in decisions:
        addition += f"### {d['title']} ({TODAY})\n"
        addition += f"- **Decisão:** {d['decision']}\n"
        addition += f"- **Causa:** {d['cause']}\n"
        addition += f"- **O que mudou:** {d['impact']}\n\n"

    # Insert after the first "---" line
    lines = content.split("\n")
    insert_idx = 0
    for i, line in enumerate(lines):
        if line.strip() == "---":
            insert_idx = i + 1
            break

    lines.insert(insert_idx, addition)
    DECISIONS_MD.write_text("\n".join(lines), encoding="utf-8")
    return len(decisions)


def write_lessons(lessons):
    if not lessons:
        return 0
    content = LESSONS_MD.read_text(encoding="utf-8") if LESSONS_MD.exists() else ""

    # Dedup: skip lessons whose title already exists in the file
    existing_titles = set(t.lower().strip() for t in re.findall(r'### .+ \[.+\] (.+)', content))
    lessons = [l for l in lessons if l.get("title", "").lower().strip() not in existing_titles]
    if not lessons:
        log("  All lessons already exist, skipping")
        return 0

    strategic = [l for l in lessons if l.get("type") == "strategic"]
    tactical = [l for l in lessons if l.get("type") != "strategic"]

    if strategic:
        addition = ""
        for l in strategic:
            addition += f"\n### 🔒 [{TODAY}] {l['title']}\n"
            addition += f"- **O que aconteceu:** {l['what_happened']}\n"
            addition += f"- **Regra:** {l['rule']}\n"
            if l.get("fix"):
                addition += f"- **Fix aplicado:** {l['fix']}\n"

        # Insert after "## 🔒 Estratégicas" header
        idx = content.find("## 🔒 Estratégicas")
        if idx >= 0:
            # Find the next line after the *(Padrões...)*  line
            next_newline = content.find("\n\n", idx)
            if next_newline >= 0:
                content = content[:next_newline] + addition + content[next_newline:]

    if tactical:
        addition = ""
        for l in tactical:
            addition += f"\n### ⏳ [{TODAY}] {l['title']}\n"
            addition += f"- **O que aconteceu:** {l['what_happened']}\n"
            addition += f"- **Regra:** {l['rule']}\n"
            if l.get("fix"):
                addition += f"- **Fix aplicado:** {l['fix']}\n"

        # Insert at the tactical section or append
        idx = content.find("## ⏳ Táticas")
        if idx >= 0:
            next_newline = content.find("\n\n", idx)
            if next_newline >= 0:
                content = content[:next_newline] + addition + content[next_newline:]
        else:
            content += "\n\n## ⏳ Táticas (30 dias)\n" + addition

    LESSONS_MD.write_text(content, encoding="utf-8")
    return len(lessons)


def update_pending(resolved, new_items):
    if not resolved and not new_items:
        return 0, 0

    content = PENDING_MD.read_text(encoding="utf-8") if PENDING_MD.exists() else ""

    # Mark resolved items
    resolved_count = 0
    for item_text in resolved:
        # Find and strikethrough
        for line_fragment in [item_text[:50]]:
            pattern = re.escape(line_fragment[:30])
            match = re.search(pattern, content)
            if match:
                # Find the full line
                start = content.rfind("\n", 0, match.start()) + 1
                end = content.find("\n", match.end())
                if end < 0:
                    end = len(content)
                line = content[start:end]
                if "~~" not in line and "✅" not in line:
                    striked = f"~~{line.strip()}~~ ✅ Resolvido auto-precompact {TODAY}"
                    content = content[:start] + striked + content[end:]
                    resolved_count += 1

    # Add new items (with dedup against existing content)
    if new_items:
        content_lower = content.lower()
        genuinely_new = []
        for item in new_items:
            # Check if any 30-char substring of the item already exists
            text_lower = item.get("text", "").lower()[:60]
            words = text_lower.split()
            key_phrase = " ".join(words[:5]) if len(words) >= 5 else text_lower
            if key_phrase and key_phrase not in content_lower:
                genuinely_new.append(item)

        if genuinely_new:
            # Only add header if it doesn't exist yet
            if f"## Novos em {TODAY} (auto-precompact)" not in content:
                addition = f"\n## Novos em {TODAY} (auto-precompact)\n\n"
            else:
                addition = ""
            for item in genuinely_new:
                urgency = "⚠️ " if item.get("urgency") == "high" else ""
                addition += f"- {urgency}**{item['text']}**\n"
            content += addition
            new_items = genuinely_new
        else:
            log("  All pending items already exist, skipping")
            new_items = []

    PENDING_MD.write_text(content, encoding="utf-8")
    return resolved_count, len(new_items)


def update_daily_log(summary):
    if not summary:
        return

    log_file = MEMORY_DIR / f"{TODAY}.md"
    content = log_file.read_text(encoding="utf-8") if log_file.exists() else f"# Log {TODAY} — Nina\n"

    # Only append if not already has auto-precompact section
    if "auto-precompact" not in content:
        content += f"\n\n## Auto-Precompact ({NOW_UTC})\n\n{summary}\n"
        log_file.write_text(content, encoding="utf-8")
        log(f"  Daily log updated: {log_file.name}")


def update_memory_md(systems):
    if not systems:
        return

    content = MEMORY_MD.read_text(encoding="utf-8") if MEMORY_MD.exists() else ""

    # Update "Última Atualização"
    content = re.sub(
        r'\*\*Data:\*\* .*',
        f'**Data:** {NOW_UTC}',
        content
    )
    content = re.sub(
        r'\*\*Logs recentes:\*\*.*',
        f'**Logs recentes:** [`memory/{TODAY}.md`](memory/{TODAY}.md)',
        content
    )

    MEMORY_MD.write_text(content, encoding="utf-8")
    log(f"  MEMORY.md updated")


def write_feedback(approved):
    if not approved:
        return 0

    data = json.loads(FEEDBACK_APPROVED.read_text()) if FEEDBACK_APPROVED.exists() else {"entries": []}

    for item in approved:
        data["entries"].append({
            "date": TODAY,
            "context": item["context"],
            "decision": "approved",
            "reason": item["reason"],
            "tags": ["auto-precompact"],
            "auto": True,
        })

    FEEDBACK_APPROVED.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(approved)


WIP_MD = MEMORY_DIR / "wip.md"


def write_wip(wip_items):
    """Write work-in-progress items to wip.md. Overwrites each run — only latest matters."""
    if not wip_items:
        # No WIP = clean state. Clear the file.
        if WIP_MD.exists():
            WIP_MD.write_text(f"# Work in Progress\n*Atualizado: {NOW_UTC}*\n\nNenhum trabalho em andamento.\n")
            log("  WIP cleared (no active work)")
        return 0

    content = f"# Work in Progress\n*Atualizado: {NOW_UTC} — gerado pelo auto-precompact*\n\n"
    for item in wip_items:
        content += f"## {item.get('task', 'Sem título')}\n"
        content += f"- **Status:** {item.get('status', '?')}\n"
        content += f"- **Próximo passo:** {item.get('next_step', '?')}\n"
        if item.get("context"):
            content += f"- **Contexto:** {item['context']}\n"
        content += "\n"

    WIP_MD.write_text(content, encoding="utf-8")
    log(f"  WIP: {len(wip_items)} items salvos")
    return len(wip_items)


# --- Main ---
def main():
    log(f"=== Auto-precompact started at {NOW_UTC} ===")

    # Collect data
    observations = get_recent_observations(hours=12)
    log(f"Observations: {len(observations)}")

    if not observations:
        log("No recent observations. Checking daily log...")

    today_log = get_today_log()
    pending_items = get_pending_items()
    existing_decisions = get_current_decisions_tail()
    existing_lessons = get_current_lessons_tail()

    if not observations and not today_log:
        log("Nothing to process. Exiting.")
        return

    log(f"Context: {len(existing_decisions.split(chr(10)))} existing decisions, {len(existing_lessons.split(chr(10)))} existing lessons, {len(pending_items.split(chr(10)))} pending items")

    # Extract with LLM (claude --print → Gemini fallback)
    log("Extracting with LLM...")
    extracted = extract_all(observations, today_log, pending_items, existing_decisions, existing_lessons)

    if not extracted:
        log("Extraction failed. Exiting.")
        return

    # Write results
    n_decisions = write_decisions(extracted.get("decisions", []))
    n_lessons = write_lessons(extracted.get("lessons", []))
    n_resolved, n_new = update_pending(
        extracted.get("pending_resolved", []),
        extracted.get("pending_new", [])
    )
    write_feedback(extracted.get("feedback_approved", []))
    n_wip = write_wip(extracted.get("work_in_progress", []))
    update_daily_log(extracted.get("session_summary", ""))
    update_memory_md(extracted.get("systems_changed", []))

    log(f"=== Auto-precompact complete ===")
    log(f"  {n_decisions} decisões")
    log(f"  {n_lessons} lições")
    log(f"  {n_resolved} pendências resolvidas / {n_new} novas")
    log(f"  {n_wip} work-in-progress")
    log(f"  Provider: claude --print (subscription) ou Gemini Flash (fallback)")


if __name__ == "__main__":
    main()
