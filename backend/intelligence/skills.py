"""Skills: read-only SKILL.md files with progressive disclosure (ported idea from Hermes).

Agents see only name + description (index in the system prompt / list_skills) and load the full
body on demand with view_skill. Agents can never write skills.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from langchain_core.tools import BaseTool, tool

SKILLS_ROOT = Path(__file__).resolve().parent / "skills"
HEAD_CHARS = 4000
MAX_SKILL_CHARS = 20_000
MAX_NAME, MAX_DESC = 64, 300
SUPPORT_DIRS = ("references", "templates", "assets", "scripts")
FRONT = re.compile(r"\A﻿?---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


@dataclass
class Skill:
    name: str
    description: str
    category: str
    path: Path
    tags: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)
    requires_tools: list[str] = field(default_factory=list)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    m = FRONT.match(text)
    if not m:
        return {}, text
    raw, body = m.group(1), m.group(2)
    try:
        meta = yaml.safe_load(raw)
        if not isinstance(meta, dict):
            raise ValueError
    except (yaml.YAMLError, ValueError):
        meta = {}
        for line in raw.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                v = v.strip()
                if v.startswith("[") and v.endswith("]"):  # naive inline list
                    meta[k.strip()] = [x.strip() for x in v[1:-1].split(",") if x.strip()]
                else:
                    meta[k.strip()] = v
    return meta, body


def _as_list(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v else [])


class SkillCatalog:
    def __init__(self, root: Path = SKILLS_ROOT):
        self.root = root
        self.skills: dict[str, Skill] = {}
        self.warnings: list[str] = []
        self.scan()

    def scan(self) -> None:
        self.skills.clear()
        for md in sorted(self.root.rglob("SKILL.md")):
            rel = md.relative_to(self.root)
            if any(p in (".git", "node_modules", "__pycache__") for p in rel.parts):
                continue
            head = md.read_text(encoding="utf-8-sig")[:HEAD_CHARS]
            meta, body = parse_frontmatter(head)
            name = str(meta.get("name") or md.parent.name)[:MAX_NAME]
            desc = str(meta.get("description") or "").strip()
            if not desc:  # fall back to the first non-heading body line
                desc = next((ln.strip() for ln in body.splitlines()
                             if ln.strip() and not ln.startswith("#")), "")
            category = rel.parts[0] if len(rel.parts) > 2 else "general"
            if name in self.skills:
                self.warnings.append(f"duplicate skill name '{name}' at {rel}; first wins")
                continue
            self.skills[name] = Skill(
                name, desc[:MAX_DESC], category, md, _as_list(meta.get("tags")),
                _as_list(meta.get("related_skills")), _as_list(meta.get("requires_tools")))

    def visible(self, available_tools: set[str], categories: set[str] | None = None) -> list[Skill]:
        """Gate by the calling agent's tools (checked at index AND view time) and categories."""
        return sorted(
            (s for s in self.skills.values()
             if all(t in available_tools for t in s.requires_tools)
             and (categories is None or s.category in categories)),
            key=lambda s: (s.category, s.name))

    def index_prompt(self, skills: list[Skill], style: str = "restrained") -> str:
        if not skills:
            return ""
        rule = (
            "Before replying, scan the skills below. If one is relevant to the task you MUST load it "
            "with view_skill(name) and follow it."
            if style == "strong" else
            "Scan the skills below. Load one with view_skill(name) only when it carries domain "
            "knowledge you lack for THIS task; do not load a skill for work you already know how to do."
        )
        lines, cat = [], None
        for s in skills:
            if s.category != cat:
                cat = s.category
                lines.append(f"  {cat}:")
            lines.append(f"    - {s.name}: {s.description}")
        return f"## Skills\n{rule}\n<available_skills>\n" + "\n".join(lines) + "\n</available_skills>"

    # ---- tool payloads -------------------------------------------------------------------
    def list_payload(self, available: set[str], categories: set[str] | None, category: str | None) -> str:
        items = [s for s in self.visible(available, categories) if category in (None, s.category)]
        return json.dumps({
            "success": True, "count": len(items),
            "skills": [{"name": s.name, "description": s.description, "category": s.category}
                       for s in items],
            "hint": "Use view_skill(name) to load a skill's full instructions."}, ensure_ascii=False)

    def view_payload(self, name: str, file_path: str | None, available: set[str],
                     categories: set[str] | None) -> str:
        visible = {s.name: s for s in self.visible(available, categories)}
        skill = visible.get(name)
        if not skill:
            return json.dumps({"success": False, "error": f"Skill '{name}' not found",
                               "available_skills": sorted(visible)[:20]}, ensure_ascii=False)
        base = skill.path.parent
        if file_path:
            target = (base / file_path).resolve()
            if ".." in Path(file_path).parts or base.resolve() not in target.parents or not target.is_file():
                avail = sorted(str(p.relative_to(base)) for d in SUPPORT_DIRS if (base / d).is_dir()
                               for p in (base / d).rglob("*") if p.is_file())
                return json.dumps({"success": False, "error": "File not found in this skill",
                                   "available_files": avail}, ensure_ascii=False)
            content = target.read_text(encoding="utf-8-sig", errors="replace")
            return json.dumps({"success": True, "name": name, "file": file_path,
                               "content": content[:MAX_SKILL_CHARS]}, ensure_ascii=False)
        text = skill.path.read_text(encoding="utf-8-sig")
        linked = sorted(str(p.relative_to(base)) for d in SUPPORT_DIRS if (base / d).is_dir()
                        for p in (base / d).rglob("*") if p.is_file())
        return json.dumps({
            "success": True, "name": name, "description": skill.description, "tags": skill.tags,
            "related_skills": skill.related, "linked_files": linked,
            "content": text[:MAX_SKILL_CHARS], "truncated": len(text) > MAX_SKILL_CHARS},
            ensure_ascii=False)


def skill_tools(catalog: SkillCatalog, available_tools: set[str],
                categories: set[str] | None = None) -> list[BaseTool]:
    """list_skills / view_skill bound to one agent's allowlist (read-only by construction)."""

    @tool
    def list_skills(category: str | None = None) -> str:
        """List available skills (name + description). Use view_skill(name) to load one."""
        return catalog.list_payload(available_tools, categories, category)

    @tool
    def view_skill(name: str, file_path: str | None = None) -> str:
        """Load a skill's full instructions, or one of its linked files (e.g. references/x.md)."""
        return catalog.view_payload(name, file_path, available_tools, categories)

    return [list_skills, view_skill]
