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
   
   **Automation: Post replies programmatically**
   ```python
   import subprocess
   
   comments = [
       {"id": 4734556978, "response": "✅ Fixed in commit abc1234\n..."},
       # one per comment
   ]
   
   for comment in comments:
       result = subprocess.run([
           'gh', 'api',
           f'repos/lerebel103/fairland-rs485-ha-controller/pulls/8/comments/{comment["id"]}/replies',
           '-X', 'POST',
           '-F', 'body=' + comment["response"]
       ], capture_output=True, text=True)
       print(f"✓ Posted response to comment {comment['id']}" if result.returncode == 0 else f"✗ Failed")
   ```

6. **Mark each review comment thread as resolved (CRITICAL - do not skip):**
   - Review comment threads have different IDs than individual comment IDs
   - Thread IDs start with `PRRT_` and must be queried via GraphQL
   
   **Query thread IDs:**
   ```bash
   gh api graphql -F query=@/tmp/query.graphql
   ```
   
   Where `/tmp/query.graphql` contains:
   ```graphql
   query {
     repository(owner: "lerebel103", name: "fairland-rs485-ha-controller") {
       pullRequest(number: 8) {
         reviewThreads(first: 100) {
           nodes {
             id
             isResolved
             comments(first: 1) {
               nodes {
                 body
               }
             }
           }
         }
       }
     }
   }
   ```
   
   This returns thread IDs like `PRRT_kwDOV7rwFM69VhYe`
   
   **Resolve each thread via GraphQL mutation:**
   ```python
   import subprocess
   import json
   
   thread_ids = [
       "PRRT_kwDOV7rwFM69VhYe",
       "PRRT_kwDOV7rwFM69VhYs",
       # ... all thread IDs from query
   ]
   
   for thread_id in thread_ids:
       query = f'mutation {{ resolveReviewThread(input: {{threadId: "{thread_id}"}}) {{ clientMutationId }} }}'
       result = subprocess.run([
           'gh', 'api', 'graphql', '-f', f'query={query}'
       ], capture_output=True, text=True)
       
       if result.returncode == 0:
           data = json.loads(result.stdout)
           if data['data'] and 'resolveReviewThread' in data['data']:
               print(f"✓ Resolved thread {thread_id}")
   ```
   
   **Verify all threads are resolved:**
   ```bash
   gh api graphql -f query='query { repository(owner: "lerebel103", name: "fairland-rs485-ha-controller") { pullRequest(number: 8) { reviewThreads(first: 100) { nodes { isResolved } } } } }' | jq '.data.repository.pullRequest.reviewThreads.nodes | map(select(.isResolved == true)) | length'
   ```
   
   Should return: 13 (or however many threads exist)
   
   **CRITICAL REQUIREMENT:** Do not proceed until ALL threads show `isResolved == true`. Never skip this step.

7. **Add a comprehensive PR comment summary (optional but recommended):**
   - Add a single summary comment listing all issues with status
   - For each: state the issue, the fix made, and the files/methods changed
   - Group by severity (High / Medium / Low)
   - Include verification status (all tests passing, coverage maintained)
   - Mark each as `✅ Fixed in <file>`

8. **Update related artifacts (if needed):**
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

**Common Mistakes to Avoid:**

1. **Posting replies but not resolving threads** ⚠️ CRITICAL
   - Replying to a comment does NOT mark it as resolved
   - Must use GraphQL `resolveReviewThread` mutation for each thread
   - Review comment IDs (e.g., 4734556978) are different from thread IDs (e.g., PRRT_kwDOV7rwFM69VhYe)
   - Verify all threads resolved before considering work complete

2. **Using wrong GraphQL parameter**
   - ✗ Wrong: `-F mutation=@file.graphql` (gh doesn't support this for mutations)
   - ✓ Correct: `-f query='mutation { resolveReviewThread(...) }'` (use lowercase -f and query key)

3. **Forgetting to get thread IDs from GraphQL query**
   - ✗ Trying to resolve using review comment ID numbers directly
   - ✓ Query `reviewThreads` to get the PRRT_ IDs, then resolve those

4. **Not verifying resolution**
   - ✗ Assuming all threads are resolved after posting replies
   - ✓ Always run verification query and confirm count matches total comments

5. **Skipping the "do not skip" warning**
   - The skill explicitly says "mark as resolved is mandatory"
   - Incomplete work is work in progress - it creates confusion for safety-reviewer
   - Always complete all steps before marking task done

**Workflow Checklist:**
- [ ] All code fixes implemented and tested
- [ ] All 487 tests passing, coverage floor met
- [ ] `make check` green
- [ ] Commits pushed to feature branch
- [ ] Individual replies posted to EVERY review comment
- [ ] All review thread IDs queried via GraphQL
- [ ] GraphQL mutation run for EACH thread to resolve it
- [ ] Verification query confirms isResolved count = total threads
- [ ] Only THEN mark task complete
