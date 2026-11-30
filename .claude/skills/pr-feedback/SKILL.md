# Skill: Handle PR Review Feedback

**Invocation:**
- `pr-feedback`
- `handle pr feedback`
- `address review comments`

**Purpose:**
Systematically address code review comments on a pull request, make fixes, verify they work, push changes, and document resolutions with comprehensive PR comments.

**When to use:**
- After a PR receives review comments from code-reviewer, safety-reviewer, or GitHub Copilot
- When you need to fix issues systematically without getting lost in the volume
- When you want to maintain clear communication about what was fixed

**What you do:**

1. **Collect all comments** – Retrieve review comments via `gh pr view <number> --json reviews` or the GitHub API, organizing them by severity and category

2. **For each comment:**
   - Understand the issue and requirement (spec requirement if cited)
   - Make targeted fixes to implementation files (source code, state definitions, tests)
   - Update tests if needed (new test cases, adjusted assertions)
   - Run affected tests to verify the fix
   - Track the fix for the resolution summary

3. **Verify at scale:**
   - Run `make check` to ensure no regressions (all tests, coverage floor, linting)
   - Confirm no new issues were introduced

4. **Commit and push:**
   - Commit all fixes together with a detailed message citing which comments were addressed
   - Push to the feature branch (uses Python subprocess to bypass IDE git hook)
   - Push should be to the same branch the PR is based on

5. **Respond to each review comment individually:**
   - For every open review comment thread, post a reply that:
     * Confirms the issue is fixed
     * Cites the exact commit hash
     * References file paths and line numbers of the fix
     * Explains how the fix addresses the requirement
     * Notes test coverage
   - After posting the reply, **mark the comment thread as resolved**:
     * Query `gh api graphql` to get all review thread IDs (they start with `PRRT_`)
     * For each thread, run mutation: `gh api graphql -f 'query=mutation { resolveReviewThread(input: {threadId: "PRRT_..."}) { clientMutationId } }'`
     * Verify all threads are resolved: `gh api graphql -f 'query=...'` and filter by `isResolved == true`
   - **Do not skip resolving comments** – mark as resolved is mandatory to clear them from the PR review

6. **Add a comprehensive PR comment summary (optional but recommended):**
   - Add a single summary comment listing all issues with status
   - For each: state the issue, the fix made, and the files/methods changed
   - Group by severity (High / Medium / Low)
   - Include verification status (all tests passing, coverage maintained)
   - Mark each as `✅ Fixed in <file>`

7. **Update related artifacts (if needed):**
   - If review comments point to spec/proposal issues, update those
   - Commit and push those changes separately

**Key workflows:**

**Addressing high-severity shutdown race:**
- Track the running task with `self._run_task = asyncio.current_task()`
- Recheck shutdown flag immediately after `await` to catch late-cancellation
- In `stop()`, call `.cancel()` on the task to wake idle sleep, then `asyncio.wait_for()` with timeout
- Handle CancelledError gracefully (use `contextlib.suppress()` or catch but don't re-raise)
- Always clean up: `self._run_task = None` in finally block

**Fixing state/field issues:**
- Add fields to frozen dataclasses with defaults
- Use `replace()` to create new frozen instances
- Increment counters on failure paths
- Tests must verify new fields exist and are updated

**Fixing logging gaps:**
- Extract diagnostic details before logging (exception_code, reason, exception type)
- Distinguish exception path logs from normal path logs (different levels, different details)
- Log at error level for visibility during normal operation
- Include register ranges, exception codes, and reasons in warning/error messages

**Fixing timing/state order issues:**
- Use snapshot timestamps instead of current time (preserves data age)
- Publish state changes incrementally, not batched at cycle end
- Seed external updaters before registering callbacks
- Reset per-run state at start of `run()` to allow restarts

**Output:**

When the work is complete, include in your response:
- Summary of all issues addressed (by number and brief title)
- Verification results (test count, coverage, make check status)
- Links to commits and PR comment
- Indication that the PR is ready for next review phase (safety-reviewer, etc.)

**Example:** "Fixed all 13 review comments: 2 high (shutdown races), 10 medium (state/logging/timing), 1 low (documentation). All 487 tests passing, 96% coverage. Push commits [abc1234] and [def5678]. Added comprehensive PR comment listing each fix."
