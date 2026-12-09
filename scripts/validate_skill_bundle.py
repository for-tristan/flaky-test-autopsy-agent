#!/usr/bin/env python3
"""Lightweight skill-bundle validator for the Flaky Test Autopsy Agent plugin.

Checks the conventions the Agent Skills spec (agentskills.io/specification) and
the Claude Code plugin format require, so the bundle installs cleanly:

  * repo root has .claude-plugin/plugin.json + marketplace.json (+ icon)
  * each skills/<name>/ bundle has a SKILL.md with valid frontmatter
  * frontmatter `name` is kebab-case, <=64 chars, and EQUALS the bundle dir name
  * `description` is present and <= 1024 chars (warns at > 900)
  * no `.claude-plugin/` inside any skill bundle (the uploader rejects it)
  * every backticked `references/<x>.md` / `scripts/<x>.sh` / `assets/<x>`
    path cited in SKILL.md resolves to a real file in the bundle
  * no edit residue (TODO/FIXME/XXX, merge markers, unresolved {{slots}})

Exit 0 = all checks passed, 1 = at least one failed. Stdlib-only.

Run:  python scripts/validate_skill_bundle.py [repo-root]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_NAME = 64
MAX_DESC = 1024
WARN_DESC = 900
RESIDUE = [
    re.compile(r"^<<<<<<<|^=======|^>>>>>>>", re.MULTILINE),  # merge markers
    re.compile(r"\{\{[^}]+\}\}"),                              # unresolved slots
    re.compile(r"\b(TODO|FIXME|XXX)\b:?\s*(?:fill|replace|write)?", re.IGNORECASE),
]


def _parse_frontmatter(text: str) -> dict | None:
    """Parse the leading YAML frontmatter block. Returns {} on best-effort."""
    if not text.startswith("---"):
        return None
    # find the closing delimiter (a line that is exactly '---')
    lines = text.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return None
    block = "\n".join(lines[1:end])
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(block)
        return data if isinstance(data, dict) else {}
    except Exception:
        # Fallback: pull name + a folded/plain description by hand.
        out: dict = {}
        m = re.search(r"^name:\s*(\S+)", block, re.MULTILINE)
        if m:
            out["name"] = m.group(1)
        # folded '>' or '|' or plain
        dm = re.search(r"^description:\s*([>|])?\s*\n((?:[ \t][^\n]*\n)+)", block, re.MULTILINE)
        if dm:
            folded = " ".join(s.strip() for s in dm.group(2).splitlines() if s.strip())
            out["description"] = folded
        else:
            dm2 = re.search(r"^description:\s*(.+)$", block, re.MULTILINE)
            if dm2:
                out["description"] = dm2.group(1).strip().strip('"').strip("'")
        return out


def _folded_desc(raw: str) -> str:
    return " ".join(s.strip() for s in raw.splitlines() if s.strip())


def _check_second_block(text: str) -> bool:
    """True if a second '---' frontmatter block appears after the first."""
    lines = text.splitlines()
    seen_first_close = False
    for line in lines[1:]:
        if line.strip() == "---":
            if seen_first_close:
                return True
            seen_first_close = True
    return False


def validate_skill(skill_dir: Path) -> list[str]:
    errs: list[str] = []
    name = skill_dir.name
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return [f"{name}: missing SKILL.md"]

    text = skill_md.read_text(encoding="utf-8")
    fm = _parse_frontmatter(text)
    if fm is None:
        errs.append(f"{name}: SKILL.md must start with a '---' frontmatter block")
        return errs

    # name
    nm = fm.get("name")
    if not nm:
        errs.append(f"{name}: frontmatter missing 'name'")
    else:
        if not NAME_RE.match(str(nm)):
            errs.append(f"{name}: name '{nm}' is not kebab-case [a-z0-9-]")
        if len(str(nm)) > MAX_NAME:
            errs.append(f"{name}: name exceeds {MAX_NAME} chars")
        if str(nm) != name:
            errs.append(f"{name}: name '{nm}' must equal the bundle dir name '{name}'")

    # description
    desc = fm.get("description")
    if not desc:
        errs.append(f"{name}: frontmatter missing 'description'")
    else:
        dlen = len(str(desc))
        if dlen > MAX_DESC:
            errs.append(f"{name}: description is {dlen} chars (cap {MAX_DESC})")
        if dlen > WARN_DESC:
            print(f"  [warn] {name}: description is {dlen} chars (>{WARN_DESC})")

    if _check_second_block(text):
        errs.append(f"{name}: more than one '---' frontmatter block")

    # no .claude-plugin inside the skill bundle
    if (skill_dir / ".claude-plugin").exists():
        errs.append(f"{name}: a skill bundle must NOT contain .claude-plugin/ "
                    "(the uploader rejects it; keep the manifest at the repo root)")

    # cited bundled paths resolve
    cited = set(re.findall(r"`(references/[^`]+|scripts/[^`]+|assets/[^`]+)`", text))
    for rel in cited:
        if not (skill_dir / rel).exists():
            errs.append(f"{name}: SKILL.md cites `{rel}` but the file is missing in the bundle")

    # edit residue across the bundle's text files
    for p in skill_dir.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix not in {".md", ".txt", ".yml", ".yaml", ".json"}:
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        for pat in RESIDUE:
            if pat.search(body):
                errs.append(f"{name}: edit residue {pat.pattern!r} in {p.relative_to(skill_dir)}")
                break

    return errs


def validate_repo(repo: Path) -> list[str]:
    errs: list[str] = []
    cp = repo / ".claude-plugin"
    if not (cp / "plugin.json").exists():
        errs.append("repo: missing .claude-plugin/plugin.json")
    if not (cp / "marketplace.json").exists():
        errs.append("repo: missing .claude-plugin/marketplace.json")
    if not (cp / "icon.png").exists():
        errs.append("repo: missing .claude-plugin/icon.png")

    skills_dir = repo / "skills"
    if not skills_dir.is_dir():
        errs.append("repo: missing skills/ directory")
        return errs
    bundles = [d for d in skills_dir.iterdir() if d.is_dir()]
    if not bundles:
        errs.append("repo: skills/ contains no skill bundle")
    for b in bundles:
        errs.extend(validate_skill(b))
    return errs


def main() -> int:
    repo = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd().resolve()
    errs = validate_repo(repo)
    if errs:
        print(f"FAIL ({len(errs)} issue(s)):")
        for e in errs:
            print(f"  - {e}")
        return 1
    print("PASS: skill bundle + plugin manifest conform to the Agent Skills / "
          "Claude Code plugin conventions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
