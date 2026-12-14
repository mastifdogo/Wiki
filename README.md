# Wiki

A personal wiki with recipes, for one person, in its own Proxmox container.
Pages are Markdown with `[[links]]`, history and search. Recipes scale with a
slider and can be read from photos. It reaches the DMS document archive
only through DMS's API.

## Install on Proxmox

On the Proxmox host, as root (`<ctid>` is a free container number):

With the repository private, the template has no public link: the
download needs a GitHub token. Make one at
<https://github.com/settings/personal-access-tokens/new>: a **fine-grained**
token, *Only select repositories* → `mastifdogo/Wiki`, *Repository permissions* →
**Contents: Read-only**, nothing else. The same token goes into the
container afterwards, so it can update itself. Keep it somewhere safe
(GitHub shows it once).

```bash
read -rs GITHUB_TOKEN && export GITHUB_TOKEN     # paste the token, then Enter
curl -fsSL -H "Authorization: Bearer $GITHUB_TOKEN" -H "Accept: application/vnd.github.raw" \
  -o pve-template.sh https://api.github.com/repos/mastifdogo/Wiki/contents/deploy/pve-template.sh
sh pve-template.sh download
```

It saves `/var/lib/vz/template/cache/debian-13-wiki_amd64.tar.zst` after
checking it against the release's `SHA256SUMS`. (While the repository is
still public, `wget` of
`https://github.com/mastifdogo/Wiki/releases/download/lxc-template/debian-13-wiki_amd64.tar.zst`
works too.)

Then:

```bash
pct create <ctid> local:vztmpl/debian-13-wiki_amd64.tar.zst --hostname wiki --unprivileged 1 --features nesting=1 --cores 1 --memory 1024 --swap 256 --rootfs local-lvm:8 --net0 name=eth0,bridge=vmbr0,ip=dhcp --password
```

**Nesting must be on**, or the services fail to start.

Before its first start, give the container the token, so first boot can
install the newest release from the private repository (in the same shell,
or with `GITHUB_TOKEN` set again):

```bash
sh pve-template.sh token <ctid>
```

It writes `/etc/wiki/github-token` inside the container (root-only). Without
it the container still starts, and its **Updates** page says to save a
token there. A token can be saved, replaced or removed on that page at any
time.

### Backups to a NAS

The wiki backs up every night to an **NFS export** on your NAS, chosen on
**Settings → Backups**. It writes to the NAS over NFSv4.2 itself (TCP port
2049, from a reserved port, as the NAS expects), so nothing is mounted on the
Proxmox host and no `chown` is needed.

1. On the NAS: a dataset of its own, NFSv4 turned on, the export limited to
   the container's address, a Mapall user that owns only that dataset, and
   "Allow non-root mount" left off. Add a periodic ZFS snapshot task on it,
   since the wiki removes its own old backups.
2. In the wiki, fill in the server, the export path, a folder inside it, the
   user and group ids to write as, and how many days to keep. Press **Test**,
   then **Save**.

The same page lists the backups on the export and downloads one for
`wiki import`. Until an export is chosen the wiki still works, and its
Settings page and `wiki doctor` say that no backups are being made. A backup
holds the pages, recipes, photos and attachments. It never holds the DMS
token, the API key or the certificate key.

A wiki that backed up to a folder mounted at `/backup` before 0.3 shows
"Backups are not set up" after updating: choose the NFS export, and remove
the old mount from the host if nothing else uses it
(`pct set <ctid> --delete mp0`, with the container stopped).

An update also keeps a copy of the database on the container's own disk, so
it can roll back if the new version doesn't start. That copy is not a backup.

### First start

```bash
pct start <ctid>
```

The container's console shows the address and the SHA-256 fingerprint of the
wiki's root certificate. Open `https://<address>/`. The browser warns until
the root certificate (`http://<address>/ca.crt`) is installed on that device;
compare its fingerprint with the console's first. How to install it on
Windows, macOS and Linux: [docs/certificate.md](docs/certificate.md); on a
phone: [docs/phone.md](docs/phone.md).

Sign in with the password first boot generated, which only root can read. On
the Proxmox host:

```bash
pct exec <ctid> -- cat /root/wiki-admin-password
```

The wiki then asks you to choose your own (4 characters or more), and the
generated one stops working.

A container made from the template installs the newest release by itself on
its first start (it needs to reach github.com). Later updates: **Settings → Updates**
(the sidebar's Updates link opens it).

Updates never change how the wiki looks, or its web server (Caddy): only the
admin pages (Settings, Updates, first setup) can get a new look. A release
that would change the rest is refused, with a message on the **Updates**
page. To take one anyway, run this in the container as root:

```bash
wiki-update --accept-look
```

### Connecting DMS

DMS is the document archive. The wiki reads `DMS_URL`, `DMS_TOKEN` and
`DMS_CA`, as the dms-api skill names them; the names from when DMS was called
DocWiki (`DOCWIKI_*`) still work, and its folder keeps its old name
(`/etc/wiki/docwiki/`).

The wiki works without DMS. To link the document archive, open
**Settings → DMS** in the browser, or run this in the container:

```bash
wiki connect
```

Either way the steps are the same:

1. DMS's address, always `https://` and a name its certificate covers
   (for example `https://dms.lan`).
2. The wiki fetches DMS's root certificate from `http://<name>/ca.crt`
   and shows its SHA-256 fingerprint. Compare it with what `dms doctor`
   prints on the DMS machine's console. Nothing is trusted until you
   confirm they are the same.
3. A token. Create it on the DMS machine, where it is shown once:

   ```bash
   dms api-token create wiki
   ```

4. The wiki asks DMS for its status and shows it. Only if that works is
   anything saved: the address and token in `/etc/wiki/docwiki/connect.env`
   (readable by the wiki's user only), the root certificate beside it.

Two things use Claude *inside DMS*, on DMS's own budget, and only
when you press the button: **Ask** sends a question and keeps the answer (the
same question is not paid for twice), and **Documents → Draft a page** has a
summary written for one tag or correspondent, which stays a draft marked
"written by Claude, unchecked" until you accept it. Both need a full-access
token (not `--read-only`). This wiki itself never sends document text
anywhere.

After that `[[doc:12]]` in a page shows the document's title and date, each
document has a page here with its text and scans, and the search box also
searches the documents. The wiki only reads from DMS. If DMS is
rebuilt it has a new root certificate: connect again and confirm the new
fingerprint.

### On a phone

Photographing recipes with the capture app, trusting the certificate on iOS
and Android, and reaching the wiki through Tailscale: [docs/phone.md](docs/phone.md).

## Inside the container

`pct enter <ctid>` on the host gives a root shell without a password.

| Command | What it does |
|---|---|
| `wiki doctor` | checks the installation: data, backups, free space, certificate (fingerprint, names, expiry), DMS, recipe reading and this month's spend |
| `wiki-tls add-name NAME` | adds a name or address the certificate covers (a Tailscale name, for example) |
| `wiki reset-admin-password` | makes a new generated password (printed, and in `/root/wiki-admin-password`); the next sign-in asks for your own |
| `wiki connect` | links DMS: address, certificate fingerprint, token |
| `wiki sync` | brings the list of DMS documents up to date now (a timer does this every five minutes) |
| `wiki backup` | makes a backup now, to the place chosen on Settings → Backups |
| `wiki export FILE` / `wiki import FILE` | everything in one file, and back (stop the wiki before importing) |

Settings are in `/etc/wiki/wiki.env`; after a change, `systemctl restart wiki wiki-worker`.

### The API key for reading recipe photos

Recipes typed in by hand need nothing. To have photos, pasted text and recipe
web pages read by Claude, open **Settings → Claude** in the wiki and paste an
Anthropic API key. The wiki asks the Claude API once
whether it accepts the key, saves it, and reads any imports that were waiting.
The most the wiki spends in a calendar month (10 dollars unless changed) is
set in the same place.

The key is kept in `/etc/wiki/keys/` inside the container, which only the wiki
can read. It is never shown again in the browser, never logged and never in a
backup, so keep your own copy. `wiki doctor` says whether a key is set and
what was spent this month. A key or cap in `/etc/wiki/wiki.env`
(`ANTHROPIC_API_KEY`, `RECIPE_SPEND_CAP_USD`) still works; what is saved on
the Settings page is used instead of it.

Recipe photos, pasted recipe text and the text of a recipe web page are the
only things this wiki sends to an outside service. Document text from DMS
is never sent anywhere by the wiki.

## Development

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-test.txt -e .
```

```bash
make test
```

```bash
WIKI_DATA_DIR=./data wiki serve --dev
```

Tests against the real services run only when asked for (what each does and
costs is at the top of `tests/test_live.py`):

```bash
WIKI_LIVE_DOCWIKI=1 DMS_URL=https://dms.lan DMS_TOKEN=... DMS_CA=./dms-ca.crt pytest tests/test_live.py
```

```bash
WIKI_LIVE_CLAUDE=1 ANTHROPIC_API_KEY=... pytest tests/test_live.py
```

Asking DMS a question and having a summary written cost its owner money,
so those two run only with `WIKI_LIVE_DOCWIKI_PAID=1` as well.

`make template VERSION=v0.0.0-dev` (as root, with `mmdebstrap` and `zstd`)
builds the container template, checks it, and in a chroot runs first boot and
fetches a page over HTTPS.

## Releases

A release is made by the Release workflow (run it by hand with a tag such as
`v1.2.3`, or push a branch named `release/v1.2.3` that points at a commit on
`main`). It runs the tests, builds the release file, and rebuilds
the container template when the middle number goes up or when asked
(`release-template/v1.2.3`). This wiki is built for DMS API version 1.1.

