# Skill4you Social Engine

**An editorial queue for AI-assisted communities, not a spam bot.**

Draft useful posts. Review the evidence. Approve an exact revision. Export it for manual publishing.

Social Engine is a local-first, dependency-free Python application with a browser dashboard and command-line interface. It helps developers and moderators maintain an editorial archive without buying a publishing subscription or sending their credentials to a social media service.

## Quick start

Requires Python 3.10+; no pip packages, API keys or cloud account.

```bash
python social_engine.py import examples/starter-posts.json
python social_engine.py serve
```

Open **http://127.0.0.1:8765** in your browser. The sample queue contains eight English-language draft discussion prompts. The sample Reddit destination is a proposed name; availability and ownership are not established. Edit the destination and verify all sources before approval.

1. Open a draft or create one.
2. Review sources, claims, affiliations and community rules.
3. Explicitly approve the current revision.
4. Export the title and Markdown body, then paste them into the platform's native editor.
5. For Reddit communities you moderate, use Reddit's own scheduled-post feature to publish at your chosen time.

The program never publishes anything to Reddit, DEV Community or Hashnode. It does not create accounts, scrape, log in, store social credentials or call social or AI APIs. Planned times are metadata only. Exported means **exported**, not published. It works offline, but must run on your computer while editing; Reddit's native scheduler handles any posts you schedule on Reddit afterward.

## What v0.1.0 does

- A durable SQLite archive in `.social-engine/queue.sqlite3`.
- JSON bulk import of drafts; duplicate import rolls back as a whole.
- Exact normalized title/body duplicate protection per destination (not semantic spam detection).
- Structural validation of titles, body length, subreddit names, source URL syntax and disclosure for Skill4you project links in title/body/sources.
- A manual review gate with an approval digest; edits invalidate approval.
- Local dashboard and Markdown-ready JSON exports for Reddit, DEV Community and Hashnode.
- No dependency on an AI provider: generate text in ChatGPT and import it as JSON.
- ProofGuard configuration for reproducible checks. ProofGuard measures test-command evidence, not factual accuracy or external delivery.

The quality checks **do not** fetch URLs, verify truth, guarantee originality, verify community rules or detect all undisclosed affiliations. A human must do these things. The local approval is a workflow aid, not a tamper-proof security boundary.

## CLI and import

```bash
python social_engine.py list
python social_engine.py approve 1 --reviewed
python social_engine.py export 1
```

The `--reviewed` flag affirms that you have actually checked the draft. Never pass it automatically as part of generation. Use `--db path/to/queue.sqlite3` **before** the command to select another archive. Import files must contain a JSON array with `title`, `body`, `platform`, `destination`, `category`, `sources` (newline-separated HTTPS URLs), `affiliation` and optional `planned_at` (ISO 8601 including timezone offset). Imported records are always drafts. See [the sample](examples/starter-posts.json).

## Security and privacy

The dashboard binds only to loopback, uses a per-session request token, checks the Host header, escapes user inputs and disables external resources. It is designed for a single trusted local operator, not public hosting or multi-user access. Keep your database and exported private material out of Git; the default paths are ignored. Back up the database while the server is stopped. No API credentials should appear in draft content or the repository.

## Verification

```bash
python -m unittest discover -s tests -v
python examples/demo.py
```

Optional: from an installed [AgentOS ProofGuard](https://github.com/Skill4you/agentos-proofguard) CLI, run `proofguard run tests`, `proofguard run demo`, then `proofguard gate` from this repository.

## Roadmap

The first release is intentionally manual-export-only. A social delivery adapter would require explicit platform authorization, secure credential storage, destination-specific permissions, human review and a verified delivery receipt. Reddit's [Responsible Builder Policy](https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy) requires approval for developer access; [native scheduled posts](https://support.reddithelp.com/hc/en-us/articles/15484443169556-Scheduled-and-Recurring-Posts) are available to eligible moderators. Do not circumvent an access restriction.

Start small: publish a few original, useful discussions weekly and adapt based on genuine feedback. Don't fabricate engagement or conceal affiliation.

## Related project

[AgentOS ProofGuard](https://github.com/Skill4you/agentos-proofguard) — evidence-based verification for coding agents.

## Italiano

Avvia i due comandi della sezione Quick start, apri l'indirizzo locale, correggi il nome della community, rivedi e approva ogni bozza. Copia il titolo e il testo esportato nel calendario nativo di Reddit. Nessuna pubblicazione è automatica e nessun canone è richiesto dal software.
