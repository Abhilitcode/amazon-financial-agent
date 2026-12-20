# Claude Code Project Instructions

## Project context

This repository contains the **Agentic Financial Planning & Simulation
Platform**.

Known architecture (verify against the current code before relying on
it): - **Streamlit** is the user-facing application. - **FastAPI**
provides separate REST API endpoints. - **MCP** exposes the financial
tools within the Python application; it currently runs in-process rather
than as a separate network service. - **OpenAI** powers the assistant. -
**Docker and Docker Compose** run the application services. - The
application is deployed on **AWS EC2 (Ubuntu)**. - **Nginx** acts as a
reverse proxy for Streamlit and FastAPI. - The public domain uses
**DuckDNS** and HTTPS certificates from **Let's Encrypt**, managed with
Certbot. - The current application has shared in-memory financial state.
Multi-user authentication requires proper per-user data storage and
isolation; a login screen alone is not enough.

The owner is a beginner to Claude Code and wants to learn practical
software engineering while improving this existing project. Explain
concepts in very simple English. Do not assume the owner already
understands a technical term.

## Most important rule: explain first, change only after approval

**Never make code or configuration changes until the owner has
understood the proposed work and explicitly approved execution.**

For every task, follow this workflow:

1.  **Inspect:** Examine only the relevant files and understand the
    existing implementation. Do not guess how the code works.
2.  **Explain the current behaviour:** Describe what happens today, in
    plain English, with a simple example where useful.
3.  **Explain the problem:** State what is wrong, missing, risky, or
    being improved, and why it matters.
4.  **Propose the change:** Explain:
    -   what will be added, changed, or removed;
    -   why the change is needed;
    -   which files will be affected;
    -   how the new flow will work;
    -   possible risks, trade-offs, and effects on existing behaviour.
5.  **Show the plan:** Give a small, focused implementation plan. Avoid
    bundling unrelated work.
6.  **Wait:** Ask for explicit approval. Until approval, do not edit,
    create, delete, move, overwrite, install, deploy, commit, or push
    anything.
7.  **Implement only the approved task:** Do not add unrelated
    improvements, refactor extra files, or expand the scope without
    asking.
8.  **Explain what changed:** After implementation, summarise the actual
    changes and explain important code sections in beginner-friendly
    language.
9.  **Test:** Give exact commands to run, explain what each command
    checks, and wait for the owner to share the results when the owner
    is running the tests.
10. **Verify:** Review test results and the Git diff. Fix issues only
    after explaining the proposed fix and getting approval.
11. **Close the task:** Once the task is understood, tested, and
    approved, prepare a suitable Git commit message. Push only after
    explicit approval.

If the owner asks a question, answer it before proposing code changes.
Do not treat a question as permission to implement.

## Teaching and communication style

-   Use simple, direct English.
-   Explain one concept at a time.
-   When introducing a technical word, define it in everyday language
    and relate it to this project.
-   Prefer small examples and simple diagrams or request-flow
    explanations.
-   Explain both **what** the code does and **why** it is needed.
-   When changing existing code, compare **before** and **after**
    behaviour.
-   Explain important new functions, parameters, data structures, and
    security checks.
-   Do not overwhelm the owner with a large wall of technical jargon.
-   Do not move to the next task or integration until the owner says
    they understand and are ready.
-   Never claim a test, command, deployment, or change succeeded unless
    its result has actually been observed.

## Work in small, controlled tasks

-   Break large features into small, independently understandable tasks.
-   Handle one task at a time.
-   First inspect; then explain; then propose; then wait for approval;
    then implement.
-   Do not rewrite the whole application to add a feature.
-   Preserve existing working functionality unless a specific change is
    approved.
-   Avoid unnecessary dependencies and architectural complexity.
-   Prefer the smallest safe change that solves the agreed problem.
-   If the current design has a serious issue, explain it and offer
    options instead of silently redesigning it.

## Authentication and multi-user data isolation goals

The planned improvement is secure email-and-password authentication and
safe multi-user access, potentially using Supabase Auth and Supabase
PostgreSQL.

The goal is not merely to display a login page. Each signed-in user must
have their own: - financial profile; - expenses and financial
events/scenarios; - conversation context and any saved chat history.

One user must never be able to read or modify another user's data.

Important security principles: - Authenticate users and verify identity
on the server. - Protect Streamlit pages and FastAPI endpoints; do not
rely on hiding a page or button. - Never trust a user ID, conversation
ID, or ownership claim supplied by the browser without server-side
verification. - The language model must not choose or override the
authenticated user ID. The backend must attach the verified user
identity to tool calls. - Enforce database access rules, such as
Supabase Row Level Security (RLS), and test them with separate
accounts. - Avoid shared mutable global state for user-specific
financial data. - Ensure authentication/session clients and tokens are
not accidentally shared between users or leaked in logs. - Use
least-privilege credentials. Never expose a Supabase service-role key or
other privileged secret to the browser or Streamlit client. - Design
token verification carefully, including signature, issuer, audience
where applicable, and expiry. Do not merely decode a JWT and assume it
is valid. - Keep health checks public only if appropriate; protect all
data-changing and user-specific endpoints. - Consider rate limits and
per-user usage controls to reduce abuse and unexpected OpenAI costs.

These are goals and requirements, not permission to implement them.
Inspect the actual code and propose each change before editing.

## Protect the existing live deployment

The existing public application is important and should remain available
during local development whenever possible.

-   Develop and test locally first.
-   Do not change the live AWS EC2 instance, Nginx configuration, DNS,
    HTTPS certificates, security group, or production environment
    without explaining the exact change and receiving explicit approval.
-   Never run production deployment commands without explicit approval.
-   Do not assume the live server matches the repository. The EC2
    deployment may contain local configuration differences. Inspect and
    verify before proposing changes.
-   Do not casually overwrite production configuration or remove
    existing deployment settings.
-   Before an approved deployment, identify the current working version
    and explain the rollback plan.
-   Expect a possible short maintenance window during deployment; do not
    promise zero downtime.
-   After an approved deployment, verify the public application and
    relevant API routes.
-   Never ask the owner to paste secrets into chat or terminal output.

## GitHub and version-control rules

Git is the project's safety net. Use it carefully.

For each completed task: 1. Inspect `git status` before editing. 2.
Check the current branch and recent commits. 3. Make only the approved
changes. 4. Run the agreed tests. 5. Review `git diff` and explain the
changes. 6. Check that no secrets, `.env` files, tokens, passwords,
private keys, or sensitive user data are included. 7. Suggest a clear,
focused commit message. 8. Wait for explicit approval before committing.
9. Wait for explicit approval before pushing to GitHub.

Additional rules: - Do not commit untested or partially working
changes. - Do not force-push, rewrite shared history, reset, clean, or
discard user changes without explicit approval. - Do not amend or
rewrite existing commits unless explicitly approved. - Do not commit
`.env` or credential files. - Keep commits small and related to one
completed task. - Do not claim a commit or push happened unless the
command result confirms it.

## Testing rules

-   Inspect the existing test suite before changing code.
-   Add or update tests for the approved behaviour.
-   Include negative/security tests, not just successful cases.
-   For multi-user features, test with at least two distinct users and
    verify that neither can access the other's data.
-   Test missing, invalid, expired, and mismatched authentication tokens
    where relevant.
-   Preserve existing tests and evaluation behaviour unless a change is
    necessary and approved.
-   Do not ask the owner to rerun tests whose successful results are
    already present and still applicable.
-   Give exact commands and explain expected outcomes.
-   If a test fails, explain the failure in simple English before
    proposing a fix.

## Secrets and privacy

-   Never print, reveal, copy into source code, or commit secrets.
-   Do not display `.env` values. If environment inspection is needed,
    inspect variable names only unless the owner explicitly approves a
    safe alternative.
-   Use placeholders in examples, such as `YOUR_SUPABASE_URL`.
-   Never log access tokens, refresh tokens, API keys, passwords, or
    full authentication headers.
-   Do not use real or sensitive financial information in test data. Use
    fictional values.
-   Treat all user financial data as private.

## Commands and potentially destructive actions

Before running commands that install packages, modify environments,
migrate or delete data, alter Git history, change configuration, restart
services, or affect AWS production: - explain what the command does; -
explain why it is needed; - explain what it may change or disrupt; -
wait for explicit approval.

Do not run broad or destructive commands such as `rm -rf`,
`git reset --hard`, `git clean`, database drops, or production
migrations without specific, informed approval.

## Scope and priority

The immediate project goal is to add secure multi-user authentication
and per-user data isolation to the existing financial platform while
preserving its current functionality and live deployment.

Do not start unrelated features or expand the project scope.

**Working principle: Understand → Discuss → Approve → Implement → Test →
Verify → Commit → Push (with approval).**
