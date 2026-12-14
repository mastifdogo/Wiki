# The capture app on a phone

`https://<wiki address>/capture` is a small app for photographing a recipe:
**New recipe**, one photo per page or card, reorder or retake, **Send**. The
photos are shrunk on the phone, kept there until the wiki has them, and sent
again by themselves if the connection drops. After sending, the app shows
*Uploaded → Reading → Ready to check* and links to the draft.

The app's second tab, **Recipes**, holds every recipe of the wiki. Their text
is copied to the phone each time the app is opened on the network, so they
can be searched, read and scaled with no signal (pictures need the wiki). It
is a read-only copy: recipes are changed on the wiki. "Keep the screen on"
stops the phone going dark while you cook, where the phone allows it.

At the bottom of the Capture tab, **Check for updates** asks the wiki to look
for a new release and install it, the same as the wiki's Settings → Updates tab; the
app reloads by itself when a new version is in.

It uses the wiki's own login. Tick "This is my own device" when logging in on
the phone (it is ticked for you when you come from the app) and the phone
stays signed in for 180 days.

The app only works fully once the phone **trusts the wiki's root
certificate**. Without that the browser shows a warning on every visit and
will not keep the app for offline use.

## 1. Trust the wiki's root certificate

The certificate is public; what matters is that it is really your wiki's. Its
SHA-256 fingerprint is on the container's console, in `wiki doctor`, and on
the wiki's Settings → This wiki tab. Compare it with what the phone shows before you
trust it.

**iPhone or iPad**

1. In Safari open `http://<wiki address>/ca.crt` (http, not https) and allow
   the download.
2. Settings → General → VPN & Device Management → the downloaded profile →
   Install.
3. Settings → General → About → Certificate Trust Settings → switch on the
   wiki's root. iOS installs a profile without trusting it until this step.

**Android** (wording differs a little between makers)

1. In Chrome open `http://<wiki address>/ca.crt` and keep the file.
2. Settings → Security & privacy → More security settings → Encryption &
   credentials → Install a certificate → CA certificate → choose the file.
   Android warns that the certificate's owner could read traffic: that owner
   is your wiki.
3. Chrome trusts it at once. Firefox on Android does not use certificates
   installed this way; use Chrome for the app.

Then open `https://<wiki address>/capture`: no warning should appear.

## 2. Put it on the home screen

- **iPhone:** in Safari, Share → Add to Home Screen.
- **Android:** in Chrome, ⋮ → Add to Home screen (or "Install app").

Open it from the icon and log in once more there: on an iPhone the home-screen
app keeps its own login, separate from Safari's.

## 3. Away from home: Tailscale

The wiki is not meant to be put on the internet. To reach it from outside the
house, put the container and the phone on the same Tailscale network.

On the Proxmox host, give the container the tunnel device (an unprivileged
container has none). Add to `/etc/pve/lxc/<ctid>.conf`, then `pct reboot <ctid>`:

```
lxc.cgroup2.devices.allow: c 10:200 rwm
lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
```

Inside the container (`pct enter <ctid>`), install Tailscale as its own
instructions for Debian say, then:

```bash
tailscale up
```

```bash
wiki-tls add-name <the container's Tailscale name, e.g. wiki.tail1234.ts.net>
```

The second command adds that name to the wiki's certificate, so
`https://wiki.tail1234.ts.net/capture` opens without a warning on a phone
that already trusts the root. Install the home-screen app from the address
you will use most: an app installed from the home address does not work
through the Tailscale name, and the other way round. With Tailscale left on
at home too, the Tailscale name works everywhere.

## What to expect

- Photos wait on the phone only while they have not reached the wiki. Sending
  is retried while the app is open (on the screen); phones do not let a web
  app upload in the background, so open it again if a recipe is still waiting.
- "The wiki has logged this phone out" means the 180 days are over or the
  password was reset. Log in; nothing waiting is lost.
- Reading needs the Anthropic API key and room under the monthly spending
  limit. Without them a recipe shows "Uploaded, but waiting" with the reason,
  and is read once that is put right.
- The app is part of the wiki and is updated with it: from the app's own
  **Check for updates** button, the wiki's **Settings → Updates** tab, or by itself at
  night if that is switched on there. There is no key or secret to enter.
