"""Project skills are the same for every tool, discoverable, and the PR thread check is correct.

Claude Code reads `.claude/skills/`, Kiro reads `.kiro/skills/`. A skill present in only one of them is
invisible to the other tool, which is how a PR review round once ended with replied but unresolved threads.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLAUDE, KIRO = ROOT / ".claude" / "skills", ROOT / ".kiro" / "skills"


def _files(base: Path) -> dict[str, bytes]:
    return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def test_both_tools_have_the_same_skills():
    claude, kiro = _files(CLAUDE), _files(KIRO)
    assert sorted(claude) == sorted(kiro), "copy the skill to both .claude/skills/ and .kiro/skills/"
    differing = [name for name in claude if claude[name] != kiro[name]]
    assert differing == [], f"skill files differ between .claude and .kiro: {differing}"


@pytest.mark.parametrize("skill", sorted(p.name for p in CLAUDE.iterdir() if p.is_dir()))
def test_every_skill_has_a_name_and_description(skill):
    text = (CLAUDE / skill / "SKILL.md").read_text()
    assert text.startswith("---\n"), f"{skill}: SKILL.md must start with YAML frontmatter"
    front = text.split("---\n")[1]
    fields = dict(line.split(":", 1) for line in front.strip().splitlines() if ":" in line)
    assert fields.get("name", "").strip() == skill
    assert len(fields.get("description", "").strip()) > 20


# ---- scripts/pr_threads.py ----------------------------------------------------------------------

_spec = importlib.util.spec_from_file_location("pr_threads", ROOT / "scripts" / "pr_threads.py")
pr_threads = importlib.util.module_from_spec(_spec)
sys.modules["pr_threads"] = pr_threads  # dataclasses look the module up while building the class
_spec.loader.exec_module(pr_threads)


def node(resolved, *authors, id="PRRT_1"):
    return {
        "id": id,
        "isResolved": resolved,
        "path": "app/x.py",
        "line": 3,
        "comments": {"nodes": [{"author": {"login": a}, "body": f"from {a}"} for a in authors]},
    }


def test_a_reply_from_someone_else_answers_the_thread():
    (t,) = pr_threads.parse_threads([node(False, "Copilot", "maintainer")])
    assert t.answered and not t.resolved and t.reviewer == "Copilot"


@pytest.mark.parametrize("authors", [("Copilot",), ("Copilot", "Copilot")])
def test_no_reply_or_only_the_reviewer_is_unanswered(authors):
    (t,) = pr_threads.parse_threads([node(False, *authors)])
    assert not t.answered


def test_a_deleted_author_does_not_break_parsing():
    n = node(False, "Copilot", "maintainer")
    n["comments"]["nodes"][1]["author"] = None
    (t,) = pr_threads.parse_threads([n])
    assert t.answered


def run(monkeypatch, capsys, command, threads_before, threads_after=None):
    calls = {"fetch": 0, "resolved": []}

    def fetch(pr):
        calls["fetch"] += 1
        return pr_threads.parse_threads(threads_before if calls["fetch"] == 1 else (threads_after or threads_before))

    def gh(*args):
        calls["resolved"].append(args[-1].removeprefix("id="))
        return '{"data": {"resolveReviewThread": {"thread": {"isResolved": true}}}}'

    monkeypatch.setattr(pr_threads, "fetch_threads", fetch)
    monkeypatch.setattr(pr_threads, "_gh", gh)
    code = pr_threads.main([command, "8"])
    return code, calls, capsys.readouterr().out


def test_check_fails_while_a_thread_is_unresolved(monkeypatch, capsys):
    code, _, out = run(monkeypatch, capsys, "check", [node(True, "a", "b"), node(False, "a", "b", id="PRRT_2")])
    assert code == 1 and "1 of 2 review threads resolved" in out and "PRRT_2" in out


def test_check_passes_when_every_thread_is_resolved(monkeypatch, capsys):
    code, _, out = run(monkeypatch, capsys, "check", [node(True, "a", "b")])
    assert code == 0 and "1 of 1" in out


def test_resolve_closes_answered_threads_and_leaves_unanswered_open(monkeypatch, capsys):
    before = [node(False, "Copilot", "me", id="PRRT_A"), node(False, "Copilot", id="PRRT_B")]
    after = [node(True, "Copilot", "me", id="PRRT_A"), node(False, "Copilot", id="PRRT_B")]
    code, calls, out = run(monkeypatch, capsys, "resolve", before, after)
    assert calls["resolved"] == ["PRRT_A"]
    assert "left open, no reply yet: PRRT_B" in out
    assert code == 1, "an unanswered thread is still open, so resolve must not report success"


def test_list_always_exits_zero(monkeypatch, capsys):
    code, _, out = run(monkeypatch, capsys, "list", [node(False, "Copilot", id="PRRT_X")])
    assert code == 0 and "NO REPLY" in out
