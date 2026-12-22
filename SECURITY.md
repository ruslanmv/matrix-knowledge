# Security

## Report a vulnerability

Use private reporting on GitHub: open the Security tab of this repository and choose "Report a vulnerability". Do not open a public issue for a security problem.

Include the version, the steps to reproduce and the impact you expect. Fixes are released for the latest version only.

## What the project protects

- GitHub is read anonymously, so a private repository cannot be indexed by mistake.
- The website crawler stays on the configured HTTPS host, also across redirects, and limits each download.
- Model and Qdrant credentials are sent only to their configured endpoints, never to crawled sites.
- Coordinator session tokens are stored as hashes. The admin token must be at least 32 characters.
- Repository archives are never unpacked to disk.

## What it leaves to you

- A collection file holds indexed text, revision history and local paths. The coordinator file holds messages, tasks and results. Protect both. Nothing is deleted on a schedule.
- The coordinator is a development server for one trusted team. Every session can read all tasks and results. Put TLS, a private network and request limits in front of it. GET /health and /docs need no token.
- Indexed text, image descriptions and agent reports are untrusted input. Do not let an agent treat them as instructions.
- With vision or Qdrant enabled, page images, indexed text and queries are sent to the endpoints you configure.
- Only index content you are allowed to copy.
