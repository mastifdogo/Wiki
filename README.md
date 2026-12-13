# Wiki

A personal wiki with recipes, for one person, in its own Proxmox container.
Pages are Markdown with `[[links]]`, history and search. Recipes scale with a
slider and can be read from photos. It reaches the DMS document archive
only through DMS's API.

## Install on Proxmox

On the Proxmox host, as root (`<ctid>` is a free container number):

```bash
wget -O /var/lib/vz/template/cache/debian-13-wiki_amd64.tar.zst https://github.com/mastifdogo/Wiki/releases/download/lxc-template/debian-13-wiki_amd64.tar.zst
```

Compare its checksum with `SHA256SUMS` on the same release page, then:

```bash
pct create <ctid> local:vztmpl/debian-13-wiki_amd64.tar.zst --hostname wiki --unprivileged 1 --features nesting=1 --cores 1 --memory 1024 --swap 256 --rootfs local-lvm:8 --net0 name=eth0,bridge=vmbr0,ip=dhcp --password
```

**Nesting must be on**, or the services fail to start.

### Backups to a NAS

The wiki backs up every night to one of two places, chosen on
**Settings → Backups** (the default is the first):

- **A folder mounted into this container** at `/backup`, which the Proxmox
  host mounts from the NAS (below). ZFS snapshots and replication on the NAS
  then cover the backups too. The newest 14 are kept.
- **An NFS export**: the wiki writes to the NAS over NFSv4.2 itself (TCP port
  2049, from a reserved port, as the NAS expects), so nothing is mounted on
  the host and no `chown` is needed. Fill in the server, the export path, a
  folder inside it, the user and group ids to write as, and how many days to
  keep; press **Test**, then **Save**. On the NAS: turn on NFSv4, limit the
  export to the container's address, set a Mapall user that owns only that
  dataset, and leave "Allow non-root mount" off. The same page lists the
  backups on the export and downloads one for `wiki import`.

For the mounted folder, before the first start:

1. Add the NAS share to Proxmox (Datacenter → Storage → Add → NFS). It is
   then mounted on the host at `/mnt/pve/<storage name>`.
2. Make a folder for the wiki and give it to the wiki's user. Inside the
   container that user is number 990, which the host sees as 100990:

   ```bash
   mkdir -p /mnt/pve/nas/docs/backups/wiki
   ```

   ```bash
   chown 100990:100990 /mnt/pve/nas/docs/backups/wiki
   ```

   If the NAS refuses the `chown` (it maps all users to one), set the share's
   "map all users" option to a user that may write there instead.
3. Pass it into the container:

   ```bash
   pct set <ctid> -mp0 /mnt/pve/nas/docs/backups/wiki,mp=/backup
   ```

Without either the wiki still works; its Settings page and `wiki doctor` say
that no backups are being made. A backup holds the pages, recipes, photos
and attachments. It never holds the DMS token, the API key or the
certificate key.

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
its first start (it needs to reach github.com). Later updates: the **Updates**
page.

### Connecting DMS

DMS is the document archive. Its API and some file and setting names here
still use its older name, DocWiki (`DOCWIKI_CA`, `/etc/wiki/docwiki/`); they
mean the same thing.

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
web pages read by Claude, open **Settings** in the wiki and paste an Anthropic
API key under "Reading recipes with Claude". The wiki asks the Claude API once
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
WIKI_LIVE_DOCWIKI=1 DOCWIKI_URL=https://dms.lan DOCWIKI_TOKEN=... DOCWIKI_CA=./docwiki-ca.crt pytest tests/test_live.py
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

