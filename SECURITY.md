# Security

Dedupearr reads your media library and, with fixes switched on, moves, relinks and deletes files in it. Please report anything security-relevant privately rather than in a public issue: use GitHub's "Report a vulnerability" button on the Security tab of this repository.

What is in place today (phase 3):

- **Files change only when you ask.** A fix runs only when someone presses its button on Dedupearr's page (or sends the same request to its API), and only with `FIX_MODE=on`. The default, `dryrun`, shows the steps and changes nothing. A fixed file goes to a holding bin first, and **Put back** works for 14 days. The nightly scan only reads, apart from deleting held files whose days are over and settling a move that a restart cut short. Mount your media read-only (`:ro`) and no file can change at all.
- **Who may change anything.** With sign-in on (the About tab, or `AUTH_USER` and `AUTH_PASSWORD`), whoever is signed in. Without it, only a browser on your own network that opens the address and port directly. A change must be sent as JSON, and one from a browser must come from Dedupearr's own page, so another website cannot make your browser change anything here.
- **Secrets.** A sign-in password set on the About tab is stored hashed. Passwords and API keys typed on the Setup tab stay in the config folder's database and are never sent back to the page. The About page shows settings but never a secret. The Plex token goes in a request header only and is never logged.
- **The public demo** runs on a fake disk on an internal network, with per-visitor rate limits, and resets every hour.
- Every push is scanned with Trivy for known vulnerabilities in the image. The full test harness is described in `docs/TESTING.md`.
