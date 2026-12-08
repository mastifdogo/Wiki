# Wiki

A personal wiki with recipes, for one person, in its own Proxmox container.
Pages are Markdown with `[[links]]`, history and search. Recipes scale with a
slider and can be read from photos. It reaches the DocWiki document archive
only through DocWiki's API.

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

### Backups to a NAS over NFS

The wiki backs up every night to `/backup` inside the container, and only
there. The Proxmox host mounts the NAS share over NFS and passes one folder
of it into the container. Do this before the first start.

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

Without this the wiki still works; its Settings page and `wiki doctor` say
that no backups are being made. A backup holds the pages, recipes, photos
and attachments. It never holds the DocWiki token, the API key or the
certificate key.

### First start

```bash
pct start <ctid>
```

The container's console shows the address and the SHA-256 fingerprint of the
wiki's root certificate. Open `https://<address>/`. The browser warns until
the root certificate (`http://<address>/ca.crt`) is installed on that device;
compare its fingerprint with the console's first. The first visit asks you to
choose the password.

A container made from the template installs the newest release by itself on
its first start (it needs to reach github.com). Later updates: the **Updates**
page.

### Connecting DocWiki

The wiki works without DocWiki. To link the document archive, open
**Settings → DocWiki** in the browser, or run this in the container:

```bash
wiki connect
```

Either way the steps are the same:

1. DocWiki's address, always `https://` and a name its certificate covers
   (for example `https://dms.lan`).
2. The wiki fetches DocWiki's root certificate from `http://<name>/ca.crt`
   and shows its SHA-256 fingerprint. Compare it with what `docwiki doctor`
   prints on the DocWiki machine's console. Nothing is trusted until you
   confirm they are the same.
3. A token. Create it on the DocWiki machine, where it is shown once:

   ```bash
   docwiki api-token create wiki
   ```

4. The wiki asks DocWiki for its status and shows it. Only if that works is
   anything saved: the address and token in `/etc/wiki/docwiki/connect.env`
   (readable by the wiki's user only), the root certificate beside it.

Two things use Claude *inside DocWiki*, on DocWiki's own budget, and only
when you press the button: **Ask** sends a question and keeps the answer (the
same question is not paid for twice), and **Documents → Draft a page** has a
summary written for one tag or correspondent, which stays a draft marked
"written by Claude, unchecked" until you accept it. Both need a full-access
token (not `--read-only`). This wiki itself never sends document text
anywhere.

After that `[[doc:12]]` in a page shows the document's title and date, each
document has a page here with its text and scans, and the search box also
searches the documents. The wiki only reads from DocWiki. If DocWiki is
rebuilt it has a new root certificate: connect again and confirm the new
fingerprint.

### On a phone

Photographing recipes with the capture app, trusting the certificate on iOS
and Android, and reaching the wiki through Tailscale: [docs/phone.md](docs/phone.md).

## Inside the container

`pct enter <ctid>` on the host gives a root shell without a password.

| Command | What it does |
|---|---|
| `wiki doctor` | checks the installation and prints the certificate fingerprint |
| `wiki-tls add-name NAME` | adds a name or address the certificate covers (a Tailscale name, for example) |
| `wiki reset-admin-password` | forgets the password; the web page then asks for a new one |
| `wiki connect` | links DocWiki: address, certificate fingerprint, token |
| `wiki sync` | brings the list of DocWiki documents up to date now (a timer does this every five minutes) |
| `wiki backup` | makes a backup to `/backup` now |
| `wiki export FILE` / `wiki import FILE` | everything in one file, and back (stop the wiki before importing) |

Settings are in `/etc/wiki/wiki.env`; after a change, `systemctl restart wiki wiki-worker`.
To read recipe photos, put an Anthropic API key in `ANTHROPIC_API_KEY` there.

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

`make template VERSION=v0.0.0-dev` (as root, with `mmdebstrap` and `zstd`)
builds the container template, checks it, and in a chroot runs first boot and
fetches a page over HTTPS.
