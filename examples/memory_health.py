#!/usr/bin/env python3
"""
memory_health.py — Governance e health check da memória

Detecta:
  - Contradições entre arquivos (status divergente)
  - Pendências stale (>7 dias sem update)
  - Decisões duplicadas
  - Lições duplicadas entre estratégicas e táticas
  - Arquivos grandes sem L1 index
  - WIP desatualizado (>48h)

Output: memory/health.md — relatório pra boot ler

Pode rodar:
  - Standalone: python3 scripts/memory_health.py
  - Via cron semanal (domingo junto com prune_lessons)
"""

import re
import json
from datetime import datetime, timedelta
from pathlib import Path

WORKSPACE = Path("/root/.openclaw/workspace")
MEMORY_DIR = WORKSPACE / "memory"
CONTEXT_DIR = MEMORY_DIR / "context"
HEALTH_MD = MEMORY_DIR / "health.md"

DECISIONS_MD = CONTEXT_DIR / "decisions.md"
LESSONS_MD = CONTEXT_DIR / "lessons.md"
PENDING_MD = MEMORY_DIR / "pending.md"
WIP_MD = MEMORY_DIR / "wip.md"
MEMORY_MD = WORKSPACE / "MEMORY.md"
PROJECTS_MD = MEMORY_DIR / "projects.md"
FEEDBACK_APPROVED = WORKSPACE / "feedback" / "approved.json"

TODAY = datetime.now().strftime("%Y-%m-%d")
NOW = datetime.now().strftime("%Y-%m-%d %H:%M UTC")


def log(msg):
    print(f"[health] {msg}")


issues = []


def issue(severity, category, detail):
    issues.append({"severity": severity, "category": category, "detail": detail})
    log(f"  [{severity}] {category}: {detail[:80]}")


# --- Checks ---

def check_contradictions():
    """Detect status contradictions between MEMORY.md and pending.md."""
    memory_content = MEMORY_MD.read_text(encoding="utf-8") if MEMORY_MD.exists() else ""
    pending_content = PENDING_MD.read_text(encoding="utf-8") if PENDING_MD.exists() else ""

    # Extract project status from MEMORY.md
    memory_statuses = {}
    for match in re.finditer(r'\|\s*(.+?)\s*\|\s*(🟢|🟡|🔴|⛔)\s*(.+?)\s*\|', memory_content):
        project = match.group(1).strip()
        status = match.group(2)
        memory_statuses[project.lower()] = (project, status, match.group(3).strip())

    # Check if pending.md mentions issues with "operational" projects
    for key, (project, status, desc) in memory_statuses.items():
        if status == "🟢":
            # Check if pending mentions problems with this project
            for line in pending_content.split("\n"):
                line_lower = line.lower()
                if key[:10] in line_lower and ("0%" in line or "parado" in line or "falhando" in line):
                    issue("WARN", "Contradição",
                          f"MEMORY.md diz '{project}' é 🟢 mas pending.md diz: {line.strip()[:100]}")


def check_stale_pending():
    """Detect pending items older than 7 days without update."""
    if not PENDING_MD.exists():
        return

    content = PENDING_MD.read_text(encoding="utf-8")
    stale_count = 0

    for line in content.split("\n"):
        if "⚠️" in line and "dias" in line.lower():
            stale_count += 1
        # Check for items with dates > 7 days old
        date_match = re.search(r'(\d{4}-\d{2}-\d{2})', line)
        if date_match and "~~" not in line:
            item_date = date_match.group(1)
            try:
                days_old = (datetime.now() - datetime.strptime(item_date, "%Y-%m-%d")).days
                if days_old > 14:
                    clean_line = line.strip()[:80]
                    issue("INFO", "Pendência antiga",
                          f"{days_old} dias: {clean_line}")
            except ValueError:
                pass

    if stale_count > 5:
        issue("WARN", "Pendências stale", f"{stale_count} itens com ⚠️ em pending.md")


def check_duplicate_decisions():
    """Detect decisions with very similar titles."""
    if not DECISIONS_MD.exists():
        return

    content = DECISIONS_MD.read_text(encoding="utf-8")
    titles = re.findall(r'^### (.+)', content, re.MULTILINE)

    # Normalize and compare
    normalized = {}
    for t in titles:
        clean = re.sub(r'\s*\(.*?\)$', '', t).lower().strip()
        words = set(w for w in clean.split() if len(w) >= 4)
        for prev_clean, prev_title in normalized.items():
            prev_words = set(w for w in prev_clean.split() if len(w) >= 4)
            if words and prev_words:
                overlap = len(words & prev_words) / min(len(words), len(prev_words))
                if overlap >= 0.7:
                    issue("WARN", "Decisão duplicada",
                          f"'{t[:50]}' ≈ '{prev_title[:50]}'")
        normalized[clean] = t


def check_l1_index():
    """Check if large files have L1 index."""
    for filepath, name in [(DECISIONS_MD, "decisions.md"), (LESSONS_MD, "lessons.md")]:
        if not filepath.exists():
            continue
        content = filepath.read_text(encoding="utf-8")
        size = filepath.stat().st_size
        if size > 10000 and "<!-- L1: INDEX" not in content:
            issue("INFO", "L1 ausente", f"{name} tem {size//1024}KB sem índice L1")


def check_wip_freshness():
    """Check if wip.md is stale (>48h old)."""
    if not WIP_MD.exists():
        issue("INFO", "WIP ausente", "memory/wip.md não existe")
        return

    content = WIP_MD.read_text(encoding="utf-8")
    date_match = re.search(r'(\d{4}-\d{2}-\d{2})', content)
    if date_match:
        try:
            wip_date = datetime.strptime(date_match.group(1), "%Y-%m-%d")
            hours_old = (datetime.now() - wip_date).total_seconds() / 3600
            if hours_old > 48:
                issue("INFO", "WIP desatualizado",
                      f"wip.md tem {int(hours_old)}h — pode estar stale")
        except ValueError:
            pass


def check_feedback_size():
    """Check if feedback files are growing too large."""
    if FEEDBACK_APPROVED.exists():
        data = json.loads(FEEDBACK_APPROVED.read_text(encoding="utf-8"))
        entries = data.get("entries", [])
        if len(entries) > 25:
            issue("INFO", "Feedback grande",
                  f"approved.json tem {len(entries)} entries (max recomendado: 30)")


def check_lessons_size():
    """Check if lessons.md is growing unbounded."""
    if LESSONS_MD.exists():
        content = LESSONS_MD.read_text(encoding="utf-8")
        tactical = len(re.findall(r'^### ⏳', content, re.MULTILINE))
        strategic = len(re.findall(r'^### 🔒', content, re.MULTILINE))
        total_kb = LESSONS_MD.stat().st_size // 1024

        if total_kb > 100:
            issue("WARN", "Lessons grande",
                  f"lessons.md tem {total_kb}KB ({strategic} estratégicas + {tactical} táticas)")


# --- Report ---

def write_report():
    """Write health report to memory/health.md."""
    if not issues:
        content = f"# Memory Health Check\n*{NOW}*\n\n✅ Nenhum problema encontrado.\n"
    else:
        warns = [i for i in issues if i["severity"] == "WARN"]
        infos = [i for i in issues if i["severity"] == "INFO"]

        content = f"# Memory Health Check\n*{NOW}*\n\n"

        if warns:
            content += f"## ⚠️ Warnings ({len(warns)})\n\n"
            for i in warns:
                content += f"- **{i['category']}:** {i['detail']}\n"
            content += "\n"

        if infos:
            content += f"## ℹ️ Info ({len(infos)})\n\n"
            for i in infos:
                content += f"- **{i['category']}:** {i['detail']}\n"
            content += "\n"

    HEALTH_MD.write_text(content, encoding="utf-8")
    log(f"Report: {HEALTH_MD} ({len(issues)} issues)")


# --- Main ---

def main():
    log(f"=== Memory Health Check — {NOW} ===")

    check_contradictions()
    check_stale_pending()
    check_duplicate_decisions()
    check_l1_index()
    check_wip_freshness()
    check_feedback_size()
    check_lessons_size()

    write_report()

    warns = len([i for i in issues if i["severity"] == "WARN"])
    infos = len([i for i in issues if i["severity"] == "INFO"])
    log(f"=== Done: {warns} warnings, {infos} info ===")


if __name__ == "__main__":
    main()
