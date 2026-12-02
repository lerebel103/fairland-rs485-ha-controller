---
name: pr-feedback
description: Address review comments on a pull request (Copilot, code-reviewer, safety-reviewer, the maintainer). Use whenever asked to fix, answer or watch PR review comments. Not finished until every review thread has a reply and is resolved.
---

# PR review feedback

The maintainer gives permission to commit, push and post. Ask once for all three before the first push of a round if it has not been given in this session.

## 1. Collect

- Unresolved threads: `uv run python scripts/pr_threads.py list <pr>`. This is the to-do list; do not rely on comment timestamps.
- General comments and review summaries: `gh pr view <pr> --comments` and `gh api repos/{owner}/{repo}/pulls/<pr>/reviews`.
- A reviewer may still be posting. After the head commit was pushed, check that the reviewer's latest review is on that commit (`commit_id` in the reviews API) before deciding there is nothing left. If a watch loop or query fails or is cut short, say so; never report "nothing new" from an incomplete check.

## 2. Triage and fix

- Check each comment against the code and the spec (the reviewer has not read the spec). Valid: fix it. Not valid or out of scope: say why in the reply, and leave the thread for the maintainer if it is a judgement call.
- Fix test-first: a test that fails on the old code and passes on the new.
- If the fix can reach the pump, run `safety-reviewer` again (`docs/ways-of-working.md`).
- A comment that exposes a gap in the design is fixed in the design or spec too.

## 3. Verify and push

- `make check` green. Show the maintainer the diff summary.
- Commit the files by name with a message that lists what was fixed, and push to the PR's branch.

## 4. Reply to every thread

One reply per thread, posted to that thread (`POST repos/{owner}/{repo}/pulls/<pr>/comments/<comment_id>/replies`). Each reply states the commit, what changed and where, and the test that covers it, or why nothing changed.

## 5. Resolve every thread, then check (do not skip)

```
uv run python scripts/pr_threads.py resolve <pr>
uv run python scripts/pr_threads.py check <pr>
```

`resolve` closes every unresolved thread that has a reply and leaves unanswered ones open. `check` exits 1 while any thread is unresolved. Replying does not resolve a thread.

## Done when

- `scripts/pr_threads.py check <pr>` exits 0, and
- the reviewer's latest review is on the current head commit, with its new threads handled the same way.

Report to the maintainer: the comments addressed, the commits, the `make check` result, and the `check` output.
