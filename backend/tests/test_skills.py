import json

from intelligence.skills import SkillCatalog, parse_frontmatter, skill_tools


def test_frontmatter_and_fallback_parsing():
    meta, body = parse_frontmatter("---\nname: x\ndescription: d: with colon\n---\nBody")
    assert meta["name"] == "x" and body == "Body"
    meta, _ = parse_frontmatter("---\nname: [broken\ndescription: ok\n---\nB")
    assert meta.get("description") == "ok"  # naive fallback on malformed YAML
    assert parse_frontmatter("no front")[0] == {}


def test_real_skills_scan_and_gating():
    cat = SkillCatalog()
    assert {"evidence-based-analysis", "fact-preservation", "change-proposals", "report-analysis"} <= set(cat.skills)
    no_tools = {s.name for s in cat.visible(set())}
    assert "change-proposals" not in no_tools  # requires propose_replace_paragraph
    assert "change-proposals" in {s.name for s in cat.visible({"propose_replace_paragraph"})}
    assert cat.skills["report-analysis"].category == "textual"


def test_progressive_disclosure_tools_and_safety(tmp_path):
    root = tmp_path / "skills" / "cat" / "my-skill"
    (root / "references").mkdir(parents=True)
    (root / "SKILL.md").write_text("---\nname: my-skill\n---\n# T\nFirst line description\n")
    (root / "references" / "a.md").write_text("ref content")
    (tmp_path / "secret.txt").write_text("secret")
    cat = SkillCatalog(tmp_path / "skills")
    assert cat.skills["my-skill"].description == "First line description"  # fallback
    lst, view = skill_tools(cat, set())
    listing = json.loads(lst.invoke({}))
    assert listing["skills"][0]["name"] == "my-skill" and "content" not in listing["skills"][0]
    full = json.loads(view.invoke({"name": "my-skill"}))
    assert "# T" in full["content"] and full["linked_files"] == ["references/a.md"]
    assert json.loads(view.invoke({"name": "my-skill", "file_path": "references/a.md"}))["content"] == "ref content"
    bad = json.loads(view.invoke({"name": "my-skill", "file_path": "../../secret.txt"}))
    assert bad["success"] is False and "secret" not in json.dumps(bad)
    missing = json.loads(view.invoke({"name": "nope"}))
    assert missing["success"] is False and "my-skill" in missing["available_skills"]


def test_index_prompt_styles():
    cat = SkillCatalog()
    sk = cat.visible({"propose_replace_paragraph"})
    assert "MUST load" in cat.index_prompt(sk, "strong")
    r = cat.index_prompt(sk, "restrained")
    assert "only when it carries" in r and "- fact-preservation:" in r
