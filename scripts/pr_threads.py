"""Review threads on a pull request: list them, resolve the answered ones, and check none is left open.

    uv run python scripts/pr_threads.py list <pr>      # every unresolved thread, and whether it has a reply
    uv run python scripts/pr_threads.py resolve <pr>   # resolve every unresolved thread that has a reply
    uv run python scripts/pr_threads.py check <pr>     # exit 1 while any thread is unresolved

A thread counts as answered when someone other than the reviewer who opened it has replied.
`resolve` never closes an unanswered thread: reply first (see `.claude/skills/pr-feedback/SKILL.md`).
Review feedback on a PR is finished only when `check` exits 0. Needs `gh`, authenticated.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass

_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          path
          line
          comments(first: 50) { nodes { author { login } body } }
        }
      }
    }
  }
}
"""

_RESOLVE = "mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }"


@dataclass(frozen=True, slots=True)
class Thread:
    id: str
    resolved: bool
    path: str
    line: int | None
    reviewer: str
    first_comment: str
    answered: bool


def parse_threads(nodes: list[dict]) -> list[Thread]:
    """Turn GraphQL review-thread nodes into threads; answered = a reply from someone other than the opener."""
    threads = []
    for node in nodes:
        comments = node["comments"]["nodes"]
        opener = (comments[0]["author"] or {}).get("login", "") if comments else ""
        answered = any((c["author"] or {}).get("login", "") != opener for c in comments[1:])
        threads.append(
            Thread(
                id=node["id"],
                resolved=node["isResolved"],
                path=node.get("path") or "",
                line=node.get("line"),
                reviewer=opener,
                first_comment=comments[0]["body"] if comments else "",
                answered=answered,
            )
        )
    return threads


def _gh(*args: str) -> str:
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:2])} failed: {out.stderr.strip()}")
    return out.stdout


def fetch_threads(pr: int) -> list[Thread]:
    owner, name = _gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip().split("/")
    nodes: list[dict] = []
    after = None
    while True:
        args = ["api", "graphql", "-f", f"query={_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}"]
        args += ["-F", f"number={pr}"] + (["-f", f"after={after}"] if after else [])
        page = json.loads(_gh(*args))["data"]["repository"]["pullRequest"]["reviewThreads"]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return parse_threads(nodes)
        after = page["pageInfo"]["endCursor"]


def _describe(t: Thread) -> str:
    where = f"{t.path}:{t.line}" if t.line else t.path
    state = "answered" if t.answered else "NO REPLY"
    summary = " ".join(t.first_comment.split())[:90]
    return f"  {t.id}  {state:8}  {where}  ({t.reviewer}) {summary}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/pr_threads.py", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["list", "resolve", "check"])
    parser.add_argument("pr", type=int, help="pull request number")
    args = parser.parse_args(argv)

    threads = fetch_threads(args.pr)
    open_threads = [t for t in threads if not t.resolved]

    if args.command == "resolve":
        for t in open_threads:
            if not t.answered:
                print(f"left open, no reply yet: {t.id}")
                continue
            result = json.loads(_gh("api", "graphql", "-f", f"query={_RESOLVE}", "-f", f"id={t.id}"))
            ok = result["data"]["resolveReviewThread"]["thread"]["isResolved"]
            print(f"{'resolved' if ok else 'NOT RESOLVED'}: {t.id}")
        open_threads = [t for t in fetch_threads(args.pr) if not t.resolved]

    print(f"PR #{args.pr}: {len(threads) - len(open_threads)} of {len(threads)} review threads resolved")
    for t in open_threads:
        print(_describe(t))
    if args.command == "list":
        return 0
    return 1 if open_threads else 0


if __name__ == "__main__":
    sys.exit(main())
