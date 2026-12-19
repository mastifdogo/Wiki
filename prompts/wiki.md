# Project: docwiki-wiki, a self-hosted personal wiki that links to a document management system, shipped as a Proxmox LXC template

Build a browser-only personal wiki. It runs in its own container and talks to a separate document management system (DocWiki, repo mastifdogo/DMS, its own container) **only through the DMS's HTTPS API**. It never touches the document files or the DMS database. Use the **proxmox-lxc-template skill** for the build script, first boot, systemd units, GitHub Actions release and docs, and read its pitfalls.md before writing the build script. Use the **docwiki-api skill** for every DMS call.

Both servers use the same HTTPS scheme: Caddy in front, each with **its own** Caddy internal CA. My devices trust both roots; the wiki trusts the DMS root for its API calls.

## My setup (edit me)
- Proxmox VE host, unprivileged container, nesting on, Debian current stable. LAN + Tailscale access, single user.
- The only NAS access is the backups folder: the host's NFSv4.2 mount at /mnt/pve/nas/docs/backups/wiki, bind-mounted into the container at /backup. The container never talks NFS itself: no NFS client in the app, no `CAP_NET_BIND_SERVICE` or any other capability for it. This is the same "backup folder" scheme Ledger, DMS and the print server use (their `docs/backup-folder.md`), so it works and reads the same way.
- Names the wiki is reached by: wiki.lan, the container IP, the Tailscale name  ← edit
- DMS address: https://dms.lan  ← edit (must be one of the DMS's `TLS_NAMES`)
- DMS API: **1.1 or later** (HTTPS only; `http://…:8080` no longer answers). Its `openapi.json` is in this repo at `contracts/dms-openapi.json`. Build and test against it; if it differs from the skill's reference, the file wins.
- GitHub repo: mastifdogo/Wiki

## Before writing code
Read this spec, both skills and the DMS OpenAPI file, ask me up to 5 questions that would change the architecture, propose a plan and file layout, and wait for my OK.

## Stack
- Python 3 from Debian in a pinned virtualenv built at image build time
- FastAPI + Jinja2 + htmx (no JS build step), uvicorn under systemd, bound to 127.0.0.1:8080
- Caddy from Debian as the HTTPS front end
- SQLite with FTS5 on the container's own disk at /var/lib/wiki/wiki.db
- httpx for the DMS client (start from the docwiki-api skill's `docwiki_client.py` as the reference for auth, errors and paging); official `anthropic` Python SDK
- No OCR packages, no PostgreSQL, no Redis

## HTTPS for the wiki (Caddy internal certificate authority)
- Caddy listens on 80 and 443 and reverse-proxies to 127.0.0.1:8080 with `tls internal`. Global options: `local_certs`, `skip_install_trust` (Caddy runs as `caddy` and must not touch the system trust store), `default_sni` set to the first name so clients connecting by IP still get a certificate. The app is never reachable except through Caddy.
- **The CA is created at first boot, never at build time.** The image must contain no Caddy PKI data (`/var/lib/caddy/.local/share/caddy`); assert that in the build and in check-template.
- `TLS_NAMES` in the env file lists the hostnames and IPs the certificate covers. First boot fills it with the container's hostname, `<hostname>.lan` and current IP. `wiki tls names`, `wiki tls add-name <name>` and `wiki tls remove-name <name>` rewrite the Caddyfile, validate it and reload Caddy (I'll add the Tailscale name this way).
- Port 80 redirects to HTTPS, with one exception: `GET /ca.crt` serves the root certificate over plain HTTP. Show the root's SHA-256 fingerprint (colon-separated hex, as `openssl x509 -fingerprint -sha256` prints it) in /etc/motd, on the status page and in `wiki doctor`.
- Proxy read timeout of at least 300 s so Ask and Draft requests aren't cut off; `request_body max_size` above the attachment limit.
- Confirm Caddy can bind 80 and 443 as its own user in an unprivileged container with nesting, and test it.
- Secure, HttpOnly, SameSite=Lax cookies. Trust X-Forwarded-* from 127.0.0.1 only. Send HSTS (no preload, no includeSubDomains). Login rate limiting keys on the real client address.
- The root key is not included in backups. Document that rebuilding the container creates a new root, with an optional manual procedure to carry the CA over (copy `pki/authorities/local/`, `chown caddy:caddy`, keys 0600, restart, compare fingerprints).
- Docs: installing the root certificate on Windows, macOS, Linux, iOS (install, then enable full trust) and Android (user CA); checking the fingerprint first; a note that the root can sign any name, so protect the container.

## Trusting the DMS certificate
- The settings page takes the DMS root certificate three ways: paste PEM, upload a file, or "Fetch from DMS", which downloads `http://<dms-host>/ca.crt`. In every case it shows the SHA-256 fingerprint and **requires me to confirm it matches the one on the DMS console/status page** before saving. Reject anything that isn't a single CA certificate (basicConstraints CA:TRUE).
- Store it at /etc/wiki/dms-ca.crt (0644 root:wiki, written via a small root-owned helper or a directory the `wiki` user may write; say which). Replacing it shows old and new fingerprints.
- The DMS client builds its SSL context from that file plus the system trust store, with hostname checking on (the same as the skill client's `DOCWIKI_CA`). There is no "skip verification" option anywhere, and http:// DMS URLs are refused rather than followed through the port-80 redirect, which would already have sent the token unencrypted.
- Distinct messages, each with its fix:
  - "DMS certificate not trusted, add or update its root certificate in Settings" (unknown issuer: no root stored, an old root, or the DMS was rebuilt and `tls.root_sha256` changed)
  - "DMS certificate doesn't cover <name>, use one of its names or add it with `docwiki tls add-name` on the DMS" (hostname mismatch)
  - "DMS certificate not valid yet or expired, check this container's clock" (time errors)
  - "DMS unreachable" (DNS, refused, timeout)
  - "DMS token rejected" (401; stop, don't retry) and "DMS is refusing this address for a few minutes" (429)
  - "DMS storage unavailable, try later" (503 on files)

## Pages
- Markdown pages stored in the database, edited in the browser with a live preview; render with raw HTML off
- Every save is a revision: history, diff and restore
- `[[Page Name]]` links with backlinks, a list of wanted (missing) pages, tags, and rename with redirects
- Image attachments stored on local disk under /var/lib/wiki and included in backups
- Pages are indexed in FTS5 on save

## DMS integration (endpoints per the docwiki-api skill)
- Settings page for the DMS base URL (https), API token and root certificate, with a "test connection" button that calls `GET /api/v1/status` with the token and shows version, NAS state, the DMS's `tls.root_sha256` (compared against the stored root) and any of the errors above. The token is stored in /etc/wiki/wiki.env, never logged, never sent to the browser.
- An optional "Open in DocWiki" link per document uses `links.web`; note in the docs that it needs the DMS root installed on that device too. Everything else goes through the wiki.
- `[[doc:123]]` (and `[[doc:123|text]]`) renders as a link with the document's title, date and a thumbnail from `GET /documents/{id}/pages/1/image`, cached briefly. A document page in the wiki shows the DMS text from `GET /documents/{id}` and lists the wiki pages that link to it. Keep `[?]` visible.
- Thumbnails and files are fetched by the wiki server and passed on to the browser, so the browser only ever talks to the wiki
- One search box: results from wiki pages and from `GET /documents?q=…`, shown in two labelled groups
- An "insert document" picker in the editor that searches the DMS
- Send `User-Agent: docwiki-wiki/<version>`; use only `/api/v1` endpoints. The wiki only reads, so it uses a read-only token (`docwiki api-token create wiki --read-only` on the DMS); never PATCH, upload, or call the DMS's `/ask` or `/summaries`
- On 401 stop and show "token rejected" with no retries, so a bad token never trips the DMS's 429 lockout; cache that state until the settings change
- If the DMS is unreachable or untrusted, pages still load and save, document links show "temporarily unavailable", and the status page says which error it is

## Claude API usage
- **Ask page**: retrieve matching wiki pages and DMS documents, then have Claude answer from those only, citing pages and document IDs with links. Say "not found" rather than guess.
- **Draft page**: on request, draft a page summarising a tag, correspondent or search, saved as a draft marked as written by Claude and unchecked, with model and prompt version kept.
- **Never send text from a document the DMS marks `local_only`.** Check the field on every document before it goes into a prompt, exclude those from retrieval, and tell me when some matches were left out for that reason.
- Model configurable (default `claude-sonnet-5-5`), versioned prompt files, monthly spend cap with tracked usage, key from the env file and never logged.
- The wiki must work fully with no API key; the Ask and Draft features show where to add it.

## Container and build (per the skill)
- /opt/wiki, /etc/wiki/wiki.env (0640 root:wiki), service user `wiki` with fixed UID/GID 990 (100990 on the host), units `wiki-web`, `wiki-backup.timer`, `wiki-firstboot`, `caddy`, plus the ordering drop-ins (Caddy after firstboot). Recommend 512 MB RAM, 1 core, 4 GB disk, with `MemoryMax=` set.
- mmdebstrap `--variant=apt` with an explicit package list including `login`, `systemd-sysv`, `dbus`, `ca-certificates`, `openssl`, network tools, `openssh-server`, `caddy`. Assert /usr/bin/login, /sbin/init, caddy and the venv's python and uvicorn.
- No secrets, host keys, machine-id, hostname, Caddy PKI data or DMS root certificate in the image. Run check-template.py on the result.
- First boot (idempotent, works without systemd): host keys, app secret, admin password in a root-only file named in /etc/motd with a forced change at first login, DB migrations, set `TLS_NAMES` and write the Caddyfile, start Caddy once to create the CA and read its fingerprint, check /backup is mounted and writable and print the exact host fix if not, write motd with the https URL and root fingerprint, state file last.
- Nightly backup to /backup: SQLite online backup as dated files with retention, a Markdown export of all pages as a zip, attachments, and a RESTORE.txt. Never include the env file, API key, DMS token or CA key. The DMS root certificate may be included (it is public). If /backup is missing, warn on the status page and never fall back elsewhere. Only write to /backup when it is a mount point (`os.path.ismount`): an empty /backup on the container's own disk is not a backup (allow `BACKUP_DIR` and `BACKUP_DIR_MOUNT_CHECK=0` for tests only). Write each backup into a hidden `.<name>.tmp` folder and rename it when complete. A failed write says what to do on the host (`chown -R 100990:100990 <folder>`, or Mapall on the NAS).
- `wiki doctor` CLI: DB, /backup mount and ownership, DMS reachable, DMS certificate trusted and covering the configured name, DMS root fingerprint matching `/status`, token valid, API key, free space, own TLS names, own leaf expiry and renewal, own root fingerprint, and the container's clock (NTP synced).
- `wiki export` and `wiki import` CLI for Markdown.

## Release
`.github/workflows/release.yml` from the skill: tests, app tarball, template, SHA256SUMS, GitHub Release with wget, sha256sum and `pct create` lines. Suffixed tags are pre-releases. State in the release notes that it needs DMS API 1.1 or later.

## Testing
pytest with the DMS mocked from `contracts/dms-openapi.json` **served over HTTPS by a test CA generated in the test run**, and Claude mocked, plus one opt-in live test for each. Test: revisions and restore, backlinks, rename redirects, combined search, DMS down, DMS certificate from an untrusted CA, DMS certificate for the wrong name, DMS root replaced (old root stored), http:// DMS URL refused, invalid token with no retry, local_only excluded from Ask and Draft, the spend cap, no API key, /backup missing, export and import round trip. In a chroot of the built image: run first boot, confirm no CA exists before it, and confirm `caddy validate` passes after it.

## Milestones (show me each before moving on)
1. Pages, editor, revisions, links and backlinks, page search
2. DMS client with certificate trust, settings page, document links, combined search
3. Ask page and draft pages with the spend cap
4. LXC template with Caddy HTTPS, first boot, backups, doctor, export
5. Release workflow and docs (`pct create`, the backup folder before first start with `sh pve-template.sh backup <ctid> /mnt/pve/nas/docs/backups/wiki` (a `backup` command in deploy/pve-template.sh, copied from Ledger's: it adds the mount point, refuses a second one, and checks uid 100990 can write there), and a `docs/backup-folder.md` with the same sections as Ledger's: what you need, the NAS share, the host's NFS storage, the folder and its owner, passing it in, checking it, how it behaves, restore, troubleshooting, moving or removing it; nesting, Tailscale tun, adding the Tailscale name to `TLS_NAMES`, trusting both roots on my devices, creating the read-only DMS token and adding it with the DMS URL and root certificate, adding the API key)

## Done means
check-template.py passes, the release has its assets, and you state plainly what was tested and what wasn't, with a list of what I should check on the first real boot: the HTTPS page loads without a warning on a device that trusts the root (by name, by IP and by Tailscale name), the motd fingerprint matches the browser's, `/ca.crt` downloads over http, "test connection" to the DMS succeeds and shows a matching fingerprint, a `[[doc:…]]` link shows its thumbnail, and the first nightly backup lands in /backup.
