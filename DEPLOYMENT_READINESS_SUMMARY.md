# Deployment Readiness Summary

**Current verdict: NOT READY.** Real OpenAI providers have never been run, and
the final end-to-end verification of this release has not been done yet.

An earlier version of this file reported the app as ready and retrieval as
passing. That was wrong: the `/rag/ask` endpoints crashed whenever they found a
match, and the old smoke test never produced a match.

Scope of the evidence below: automated tests and disposable Docker stacks on
Windows with Docker Desktop, mock AI providers. Nothing here shows that a live
deployment works.

## Fixed since the audit

| Area | Fix |
|---|---|
| Retrieval | `/rag/ask` and its stream no longer crash on a match |
| Ingestion | Size caps, batched embeddings, all-or-nothing saves, parsing off the request loop |
| Chat and sign-in | Follow-ups stay in one chat; expired sessions return to sign-in; citations stay visible |
| Access and cost | Invitation-only registration, daily question limit, no extra AI call for titles |
| Dependencies | `pypdf` and frontend packages upgraded; Python versions locked with hashes |
| Privacy | Exception messages, configuration values and provider request bodies kept out of logs |
| Input and browser | Request and field limits, bounded metric labels, security headers |
| Deployment | Caddy HTTPS, only the proxy public, settings reach the app, per-client rate limits |
| Recovery | Verified backup, non-destructive restore, rollback across database changes |
| Checks and UI | Smoke test requires citations; unused settings hidden |

## Open before deployment

| Item | Status |
|---|---|
| Real OpenAI answers and embeddings | NOT VERIFIED |
| Default similarity threshold (0.7) with real embeddings | NOT VERIFIED: it may reject relevant matches |
| Clean-copy production verification of the final code | NOT DONE |
| GitHub Actions for this release | NOT RUN (it runs on pull requests to `main` and pushes to `main`) |
| Real domain, trusted certificate, server firewall | NOT VERIFIED |
| Scripts on a Linux server | NOT VERIFIED |
| Uptime monitoring and error tracking | NOT SET UP |
| Restore from an off-server backup | NOT PRACTISED |

## Known limitations

- Mock providers only match the exact question text; they are not for real use.
- No vector index: similarity search scans each user's sections. Fine for a few users.
- No email verification: whoever registers a listed address first gets the account.
- No password reset or in-app way to disable a user. Removing an address from the
  list does not disable an existing account.
- The sign-in token is kept in browser storage and cannot be revoked before it
  expires (30 minutes by default).
- The daily limit counts questions only. Uploads and `/rag/search` also use paid
  embeddings; the OpenAI hard spend limit is the overall cap.
- Uploads are processed during the request. A long upload keeps a database
  connection open while embeddings are created.
- A request under 11 MiB can be read before the sign-in check. Slow or very
  numerous connections are not specifically handled.
- Unexpected 500 responses may lack the security headers (not tested).
- Visitors using IPv6 may share a rate limit, depending on Docker networking.
- No container memory limits or log size limits are configured.
- Vulnerability scans covered Python and npm packages on the day they were run,
  not the container operating system. CI does not scan dependencies.
- One server and one API container; no high availability. The planned server
  size has not been load tested.
- Mobile layout has not been tested.
