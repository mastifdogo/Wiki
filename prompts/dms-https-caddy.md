> **Superseded.** The docwiki-api skill now documents DocWiki API 1.1, which already serves HTTPS only through its own certificate authority (`/ca.crt`, `docwiki tls add-name`, `tls.root_sha256` in `/status`). Kept for reference; don't run it unless your DMS is older than 1.1.

# Change request: docwiki-dms, serve HTTPS through Caddy with its own internal certificate authority

DocWiki (mastifdogo/DMS) currently serves its web pages and `/api/v1` over plain HTTP on port 8080. Put Caddy in front of it with Caddy's internal CA, so that browsers and API clients (the wiki and anything else) use HTTPS and verify the certificate against a root I install myself. This is a change to an existing app shipped as a Proxmox LXC template. Use the **proxmox-lxc-template skill** for the build script, first boot, units, release and docs, and read its pitfalls.md before touching the build script. Use the **docwiki-api skill** for the current API and update it where this changes it.

## My setup (edit me)
- Proxmox VE host, unprivileged container, nesting on, Debian current stable. LAN + Tailscale access, single user.
- Names the DMS is reached by: dms.lan, the container IP, the Tailscale name  ← edit
- GitHub repo: mastifdogo/DMS

## Before writing code
Read this spec, the repo, the skill and its pitfalls, then ask me up to 5 questions that would change the design, propose a plan and the list of files you'll change, and wait for my OK.

## What changes
- Caddy from Debian listens on 80 and 443 and reverse-proxies to the app, which now binds to **127.0.0.1:8080 only**. Nothing reaches the app except through Caddy. Remove plain-HTTP access to the API; there is no "allow HTTP" switch.
- Certificates come from Caddy's internal issuer (`tls internal`, `local_certs`). Set `skip_install_trust` in the global options: Caddy runs as the `caddy` user and must not try to write the system trust store.
- **The CA is created at first boot, never at build time.** The image must contain no Caddy PKI data (`/var/lib/caddy/.local/share/caddy`); assert that in the build script and in check-template.py.
- `TLS_NAMES` in the env file lists every hostname and IP the certificate covers. First boot fills it with the container's hostname, `<hostname>.lan` and current IP. Add `docwiki tls names` (show), `docwiki tls add-name <name>` and `docwiki tls remove-name <name>`, which rewrite the Caddyfile, validate it and reload Caddy. Set `default_sni` to the first name so clients that connect by IP still get a certificate.
- Port 80 redirects to HTTPS with one exception: `GET /ca.crt` serves the **root** certificate (PEM, `application/x-pem-file`) over plain HTTP, no token needed. Also serve it at `https://…/ca.crt`.
- Show the root's SHA-256 fingerprint (colon-separated hex, the format `openssl x509 -fingerprint -sha256` prints) in /etc/motd, on the Status page, in `docwiki doctor`, and in `GET /api/v1/status` as `tls.root_sha256`, with `tls.names` and `tls.leaf_expires`.
- Confirm Caddy can bind 80 and 443 as its own user in an unprivileged container with nesting (Debian's unit grants `CAP_NET_BIND_SERVICE`); test it rather than assume, and document the fix if the host denies it.
- Web login cookies: Secure, HttpOnly, SameSite=Lax. Trust X-Forwarded-For/Proto from 127.0.0.1 only (uvicorn `--proxy-headers --forwarded-allow-ips 127.0.0.1`). Send HSTS (no `preload`, no `includeSubDomains`).
- The 429 lockout for bad tokens must key on the real client address from X-Forwarded-For (set by Caddy), not on 127.0.0.1, or one bad client would lock out everyone. Add a test.
- Upload size and timeouts: set Caddy's `request_body max_size` to at least the app's upload limit, and a proxy read timeout of at least 300 s so `/ask` and `/summaries` (up to 2 minutes) are not cut off. Test a large upload and a slow response through Caddy.
- `systemd` ordering: the app before Caddy, a drop-in so Caddy starts after `docwiki-firstboot`, and `MemoryMax=` on both.

## Backups and rebuilds
- Never put the CA's root key in backups. Document that rebuilding the container creates a new root, which every device and every API client (the wiki) must trust again; give an optional manual procedure to carry `pki/authorities/local/` over to a new container (copy as root, `chown caddy:caddy`, mode 0600 on keys, restart Caddy, compare fingerprints).
- Caddy renews the intermediate (7 days) and leaf (12 hours) on its own; the root lasts 10 years. `docwiki doctor` warns if Caddy has not renewed in time.

## Existing installs (upgrade path)
- A container already running an older release must keep working after upgrading in place: the upgrade installs Caddy, creates the CA, sets `TLS_NAMES`, rebinds the app to 127.0.0.1 and prints the new https URL and fingerprint. Write it as an idempotent `docwiki upgrade-tls` that the normal upgrade runs.
- The release notes say in bold that API clients must change `http://…:8080` to `https://<name>` and trust the new root, and how.

## API contract
- Paths, bodies and auth stay the same; only the scheme and port change. Set `servers` in `openapi.json` to `https://{host}/api/v1`. Add `tls` to the `/status` schema as above. Bump the API minor version and attach `openapi.json` to the release as before.
- Update the API docs and client in this repo (`references/api.md` or wherever the API reference lives, and `docwiki_client.py`), and write the replacement text for the docwiki-api skill's SKILL.md ("What you need from the user" address example and the "Plain HTTP" section) as `docs/skill-update.md` for me to apply, since the skill may not live in this repo. Changes: base address is https, add `DOCWIKI_CA` (path to the root PEM) used together with the system store, and turn a certificate failure into its own error ("certificate not trusted: install DocWiki's root from /ca.crt and check its fingerprint"), separate from unreachable and 401. No option to skip verification anywhere.

## Docs
- Installing the root on Windows, macOS, Linux (Debian/Ubuntu and Fedora), iOS (install profile, then enable full trust) and Android (user CA; note that many apps ignore user CAs, browsers don't).
- Checking the fingerprint against the console before trusting it.
- A note that this root can sign any name and its key lives in the container, so protect the container like a password manager.

## Testing
- Existing tests still pass with the app on 127.0.0.1.
- In a chroot of the built image: no Caddy PKI exists before first boot; after first boot `caddy validate` passes on the generated Caddyfile and the root and fingerprint exist.
- In a test container (or documented as untested if none): `curl --cacert ca.crt https://<name>/api/v1/status` works for each name in `TLS_NAMES`, plain `curl` fails on verification, `http://<name>/ca.crt` returns the root, other http paths redirect, port 8080 is closed from outside, the lockout uses the client address, a 100 MB upload and a 2-minute `/ask` succeed through Caddy.

## Done means
check-template.py passes, the release has its assets and the updated `openapi.json`, and you state plainly what was tested and what wasn't, with a first-boot checklist: the https page loads without a warning on a device that trusts the root, the fingerprint in motd matches the one in the browser, `/ca.crt` downloads over http, the API works over https by name and by IP, and the old port 8080 is unreachable from the LAN.
