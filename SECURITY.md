# Security Policy

## Reporting a vulnerability

If you discover a security issue in a deployment of this software, **use GitHub private vulnerability reporting** on the repository that holds that deployment (Security tab → Advisories → Report a vulnerability).

Do **not** open a public GitHub issue that contains a live token, password, or private key.

When reporting, include:

- Affected repository and deployment context
- Version or commit SHA
- Impact and suggested severity
- A **masked** indicator of any secret (prefix only), not the full value

## Threat model (self-hosted)

Operating a factory-connected repository on your own infrastructure implies the following risks and controls:

- **Forged webhooks:** Public webhook routes must verify **HMAC-SHA256** on the **raw request body** with constant-time comparison before parsing JSON or writing to the database.
- **Forged workflow callbacks:** Callback endpoints must verify `ORCHESTRATOR_CALLBACK_SECRET` with constant-time comparison. Weak or missing secrets allow arbitrary status updates.
- **Theft of provider and integration tokens:** Protect `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `GH_TOKEN` / `GITHUB_TOKEN`, `CURSOR_API_KEY`, and deployment hook URLs configured for your environment. Never commit them or expose them via public client variables.
- **Secrets in pull request diffs:** The factory engine scans added diff lines for high-confidence credential shapes as a **backstop**. This does not replace GitHub secret scanning or credential rotation.
- **Factory checkout isolation:** CI checks out the centralized factory read-only alongside this repository. Automated stages must mutate only this target checkout.
- **Environment files:** Do not commit `.env` files or place real keys in `.env.example`. Use placeholders and local-only secret stores.
