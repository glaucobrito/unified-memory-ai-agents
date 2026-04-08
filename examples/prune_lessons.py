#!/usr/bin/env python3
"""
prune_lessons.py — Poda automática de lições táticas

- Remove lições ⏳ com mais de 30 dias
- Remove lições ⏳ duplicatas de lições 🔒 (mesma essência)
- Preserva todas as lições 🔒 (permanentes)

Pode rodar:
  - Standalone: python3 scripts/prune_lessons.py
  - Via cron semanal (domingo)
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

LESSONS_MD = Path("/root/.openclaw/workspace/memory/context/lessons.md")
CUTOFF_DAYS = 30


def log(msg):
    print(f"[prune_lessons] {msg}")


def parse_lessons(content):
    """Split lessons.md into header + individual lesson blocks."""
    lines = content.split("\n")
    header_lines = []
    lessons = []
    current = None

    for line in lines:
        if line.startswith("### "):
            if current:
                lessons.append(current)
            current = {"header": line, "body": [], "type": None, "date": None, "title": ""}

            # Parse type
            if "🔒" in line:
                current["type"] = "strategic"
            elif "⏳" in line:
                current["type"] = "tactical"

            # Parse date [YYYY-MM-DD]
            date_match = re.search(r'\[(\d{4}-\d{2}-\d{2})\]', line)
            if date_match:
                current["date"] = date_match.group(1)

            # Parse title (after date bracket)
            title_match = re.search(r'\] (.+)', line)
            if title_match:
                current["title"] = title_match.group(1).strip()

        elif current:
            current["body"].append(line)
        else:
            header_lines.append(line)

    if current:
        lessons.append(current)

    return header_lines, lessons


def normalize_title(title):
    """Normalize title for comparison."""
    t = title.lower().strip()
    # Remove common prefixes/suffixes
    t = re.sub(r'^(fix|bug|issue|problema|erro|regra)[\s:—-]+', '', t)
    # Remove punctuation
    t = re.sub(r'[^\w\s]', ' ', t)
    # Collapse whitespace
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def is_duplicate_of_strategic(tactical, strategic_titles):
    """Check if a tactical lesson duplicates a strategic one."""
    t_norm = normalize_title(tactical["title"])
    if not t_norm:
        return False

    for s_title in strategic_titles:
        s_norm = normalize_title(s_title)
        # Check substring match (either direction)
        if len(t_norm) > 10 and len(s_norm) > 10:
            # Extract key words (3+ chars)
            t_words = set(w for w in t_norm.split() if len(w) >= 3)
            s_words = set(w for w in s_norm.split() if len(w) >= 3)
            if t_words and s_words:
                overlap = len(t_words & s_words) / min(len(t_words), len(s_words))
                if overlap >= 0.6:
                    return True
    return False


def main():
    if not LESSONS_MD.exists():
        log("lessons.md not found")
        return

    content = LESSONS_MD.read_text(encoding="utf-8")
    header_lines, lessons = parse_lessons(content)

    cutoff_date = (datetime.now() - timedelta(days=CUTOFF_DAYS)).strftime("%Y-%m-%d")
    strategic_titles = [l["title"] for l in lessons if l["type"] == "strategic"]

    kept = []
    pruned_expired = 0
    pruned_duplicate = 0

    for lesson in lessons:
        if lesson["type"] != "tactical":
            kept.append(lesson)
            continue

        # Check age
        if lesson["date"] and lesson["date"] < cutoff_date:
            log(f"  EXPIRED: {lesson['title'][:60]}")
            pruned_expired += 1
            continue

        # Check duplicate of strategic
        if is_duplicate_of_strategic(lesson, strategic_titles):
            log(f"  DUPLICATE: {lesson['title'][:60]}")
            pruned_duplicate += 1
            continue

        kept.append(lesson)

    if pruned_expired == 0 and pruned_duplicate == 0:
        log("Nothing to prune")
        return

    # Rebuild file
    output = "\n".join(header_lines)
    for lesson in kept:
        output += lesson["header"] + "\n"
        output += "\n".join(lesson["body"])

    LESSONS_MD.write_text(output, encoding="utf-8")
    log(f"=== Pruned: {pruned_expired} expired + {pruned_duplicate} duplicates = {pruned_expired + pruned_duplicate} removed ===")
    log(f"Kept: {len(kept)} lessons ({len([l for l in kept if l['type'] == 'strategic'])} strategic + {len([l for l in kept if l['type'] == 'tactical'])} tactical)")


if __name__ == "__main__":
    main()
