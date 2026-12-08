# Trusting the wiki's root certificate

The wiki answers only over HTTPS, with a certificate signed by a certificate
authority that the container created for itself on its first start. A device
shows a warning until it has been told to trust that authority's **root
certificate**. This is done once per device.

The root certificate is public. Download it from
`http://<wiki address>/ca.crt` (http, not https: it is the one thing served
without encryption).

A file fetched that way proves nothing by itself, so **check its fingerprint
before trusting it**. The wiki's SHA-256 fingerprint is on the container's
console at login, in `wiki doctor`, and on the Settings page. Each section
below says how to see the fingerprint of the file you downloaded; the two
must be the same.

Phones and tablets: [phone.md](phone.md).

## Windows

Fingerprint, in PowerShell:

```powershell
certutil -hashfile ca.crt SHA256
```

Install, in PowerShell opened with **Run as administrator**:

```powershell
certutil -addstore -f Root ca.crt
```

Or without a command line: double-click `ca.crt` → Install Certificate →
Local Machine → "Place all certificates in the following store" → **Trusted
Root Certification Authorities**.

Edge and Chrome use it after a restart of the browser. Firefox keeps its own
list: Settings → Privacy & Security → Certificates → View Certificates →
Authorities → Import, and tick "Trust this CA to identify websites".

## macOS

Fingerprint, in Terminal:

```bash
openssl x509 -in ca.crt -noout -fingerprint -sha256
```

Install:

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ca.crt
```

Or: double-click `ca.crt` so it opens in Keychain Access, find it under the System
keychain (it is named "Caddy Local Authority", after the web server that
made it), open it, and under Trust set "When using this
certificate" to **Always Trust**. A certificate that is only added, without
this step, is still not trusted.

Safari and Chrome use it at once. Firefox: as for Windows above.

## Linux

Fingerprint:

```bash
openssl x509 -in ca.crt -noout -fingerprint -sha256
```

Debian, Ubuntu and relatives:

```bash
sudo cp ca.crt /usr/local/share/ca-certificates/wiki-ca.crt
```

```bash
sudo update-ca-certificates
```

Fedora and relatives:

```bash
sudo cp ca.crt /etc/pki/ca-trust/source/anchors/wiki-ca.crt
```

```bash
sudo update-ca-trust
```

That covers command-line programs such as `curl`. Browsers on Linux keep
their own lists:

- Chrome or Chromium: Settings → Privacy and security → Security → Manage
  certificates → Authorities → Import, and tick "Trust this certificate for
  identifying websites".
- Firefox: Settings → Privacy & Security → Certificates → View Certificates →
  Authorities → Import.

## DocWiki's pages need DocWiki's root too

The wiki and DocWiki each have their own certificate authority. Trusting the
wiki's root makes the wiki open without a warning, and everything the wiki
shows from DocWiki (text, scans, page images) comes through the wiki, so it
needs nothing more.

A link that opens **DocWiki's own page** for a document ("Open in DocWiki")
goes to DocWiki directly. For that, the device also needs DocWiki's root
certificate, from `http://<docwiki address>/ca.crt`, installed in the same
way. Check that one against the fingerprint on DocWiki's console
(`docwiki doctor`).

## When the certificate changes

- A new name or address for the wiki (`wiki-tls add-name <name>`) does not
  change the root: devices that trust it need nothing.
- A container made anew from the template has a new certificate authority.
  Remove the old root from each device and install the new one. Restoring a
  backup does not bring the old one back: the authority's key is never in a
  backup.
- `wiki doctor` shows how long the root is still valid.
