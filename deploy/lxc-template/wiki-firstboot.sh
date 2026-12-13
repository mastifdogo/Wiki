#!/bin/sh
# First boot of a container made from the template. Installed as
# /usr/local/sbin/wiki-firstboot and run once by wiki-firstboot.service, before
# the wiki and before Caddy. It gives every container its own:
#   - SSH host keys (if Proxmox didn't make them)
#   - the names its certificate covers (TLS_NAMES) and Caddy's configuration,
#     so that Caddy creates this container's own certificate authority when it
#     starts. The template holds no certificate authority at all.
#   - the first password, generated into the root-only /root/wiki-admin-password;
#     the first sign-in asks for the admin's own (4 characters or more)
# Safe to run again: it stops at once if the state file exists, and each step
# checks before it acts. Works without systemd, so it can be tried in a chroot.
set -eu

APP=wiki
# On the container's own disk, never in the data directory (which could be a
# mount that an earlier container already used).
STATE=/etc/$APP/provisioned
ENV_FILE=/etc/$APP/$APP.env
DATA_DIR=/var/lib/$APP
PKI=/var/lib/caddy/.local/share/caddy

log() { echo "$APP-firstboot: $*"; }
[ -f "$STATE" ] && { log "already provisioned"; exit 0; }

if command -v ssh-keygen >/dev/null 2>&1 && ! ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1; then
	log "generating SSH host keys"
	ssh-keygen -A
fi

# --- A certificate authority must not have come with the image -------------------
if [ -e "$PKI/pki" ] && [ ! -e /etc/$APP/ca-created ]; then
	log "removing a certificate authority that came with the image"
	rm -rf "$PKI"
fi
: >/etc/$APP/ca-created

# --- The settings file: this container's own, holding no key or token yet ------------
if [ ! -e "$ENV_FILE" ]; then
	log "writing $ENV_FILE"
	install -m 0640 -o root -g "$APP" "/usr/local/share/$APP/wiki.env.example" "$ENV_FILE"
fi

# --- The names the certificate covers ---------------------------------------------
if [ -z "$(sed -n 's/^TLS_NAMES=//p' "$ENV_FILE" | tail -n1)" ]; then
	host=$(hostname 2>/dev/null || cat /etc/hostname 2>/dev/null || echo wiki)
	host=${host%%.*}
	names="$host,$host.lan"
	# Wait a little for DHCP, so the address is covered too.
	i=0
	ips=""
	while [ $i -lt 20 ]; do
		ips=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -v '^127\.' || true)
		[ -n "$ips" ] && break
		[ -d /run/systemd/system ] || break
		sleep 1
		i=$((i + 1))
	done
	for ip in $ips; do names="$names,$ip"; done
	log "the certificate will cover: $names"
	sed -i "s|^TLS_NAMES=.*|TLS_NAMES=$names|" "$ENV_FILE"
	grep -q '^TLS_NAMES=' "$ENV_FILE" || echo "TLS_NAMES=$names" >>"$ENV_FILE"
fi
wiki-tls render

# --- The data directory -----------------------------------------------------------
if ! runuser -u "$APP" -- sh -c "touch $DATA_DIR/.write-test && rm $DATA_DIR/.write-test" 2>/dev/null; then
	log "WARNING: $DATA_DIR is not writable by the $APP user (UID $(id -u "$APP"))."
	log "         On the Proxmox host: chown $((100000 + $(id -u "$APP"))):$((100000 + $(id -g "$APP"))) <the mounted directory>"
fi
runuser -u "$APP" -- env WIKI_DATA_DIR="$DATA_DIR" /usr/local/bin/wiki migrate >/dev/null

# --- The first password: generated, read from a root-only file, changed at once ------
# Never chosen by whoever reaches the page first (pitfall 15).
PASSWORD_FILE=/root/$APP-admin-password
if [ ! -s "$PASSWORD_FILE" ]; then
	password=$(runuser -u "$APP" -- env WIKI_DATA_DIR="$DATA_DIR" /usr/local/bin/wiki set-password --generate --if-unset)
	if [ -n "$password" ]; then
		log "the first password is in $PASSWORD_FILE"
		(umask 077 && printf '%s\n' "$password" >"$PASSWORD_FILE")
		chmod 0600 "$PASSWORD_FILE"
	fi
fi

# --- Backups go to /backup, a folder mounted from the host, or nowhere --------------
if ! mountpoint -q /backup 2>/dev/null; then
	log "NOTE: /backup is not mounted, so no backups will be made. The Settings page says so too."
	log "      On the Proxmox host: pct set <ctid> -mp0 <a folder on the NAS>,mp=/backup"
elif ! runuser -u "$APP" -- sh -c "touch /backup/.write-test && rm /backup/.write-test" 2>/dev/null; then
	log "WARNING: /backup is not writable by the $APP user."
	log "         On the Proxmox host: chown $((100000 + $(id -u "$APP"))):$((100000 + $(id -g "$APP"))) <the mounted folder>"
fi

# Until wiki-motd has the certificate's fingerprint (a moment after Caddy starts).
cat >/etc/issue <<ISSUE
Debian GNU/Linux \\n \\l

  Wiki: open https://\\4/ in a web browser (first password: cat /root/wiki-admin-password)

ISSUE

# The template may be months old: ask the updater to install the newest
# release now. wiki-update.path starts it as soon as the file appears.
UPDATE_DIR=$DATA_DIR/update-config
if [ -d "$UPDATE_DIR" ]; then
	log "asking the updater to install the newest release"
	runuser -u "$APP" -- touch "$UPDATE_DIR/run-now" || true
fi

# Last, so a run that failed part-way is tried again at the next boot.
date -u +%Y-%m-%dT%H:%M:%SZ >"$STATE"
log "done"
