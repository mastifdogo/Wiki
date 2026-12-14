#!/bin/sh
# Installs the wiki from an unpacked release. The one install path: the
# container template's build, the updater and a manual install all run this,
# as root, from the release's top directory:
#   sh deploy/install.sh
# It installs the program and its units; it creates no secrets and no data.
# Safe to run again. Needs: python3, python3-venv.
set -eu

APP=wiki
APP_UID=${APP_UID:-990}                 # fixed, so a host folder can be chown'ed 100990
LIB=/usr/local/lib/$APP
ETC=/etc/$APP
DATA=/var/lib/$APP
here=$(cd "$(dirname "$0")/.." && pwd)
log() { echo "$APP-install: $*"; }

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
for f in VERSION requirements.lock look.lock wheels deploy/wiki.service; do
	[ -e "$here/$f" ] || { echo "$here is not a wiki release (no $f)" >&2; exit 1; }
done

# --- Caddy: the Caddy project's own package, pinned by version and SHA-256
# (deploy/caddy-install.sh), not Debian's much older one. An install that has a
# Caddy already keeps it if the download fails, and is upgraded next time. ------
if ! sh "$here/deploy/caddy-install.sh"; then
	command -v caddy >/dev/null 2>&1 || { echo "Caddy could not be installed (deploy/caddy-install.sh)" >&2; exit 1; }
	log "WARNING: Caddy was not upgraded; the installed one is kept"
fi
install -D -m 0755 "$here/deploy/caddy-install.sh" "/usr/local/share/$APP/caddy-install.sh"

# --- The service user ------------------------------------------------------------
getent group "$APP" >/dev/null || groupadd --system --gid "$APP_UID" "$APP"
getent passwd "$APP" >/dev/null || useradd --system --uid "$APP_UID" --gid "$APP" \
	--home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$APP"

# --- Directories: who may write what ---------------------------------------------
install -d -m 0755 "$ETC"                                    # holds a 0640 env file; the root certificate is public
install -d -m 0750 -o "$APP" -g "$APP" "$DATA" "$DATA/media"
install -d -m 0700 -o "$APP" -g "$APP" "$ETC/docwiki"         # the DMS address, token and root: the wiki's alone
install -d -m 0700 -o "$APP" -g "$APP" "$ETC/keys"            # the API key and cap saved on the Settings page
install -d -m 0750 -o "$APP" -g "$APP" "$DATA/update-config"  # the wiki asks here: run-now, auto
install -d -m 0750 -o root -g "$APP" "$DATA/update-status"    # the updater answers here
install -d -m 0700 -o root -g root "/var/cache/$APP-update"   # downloads, the previous version

# --- The program, in its own virtualenv, from the release's pinned wheels ---------
log "installing $(cat "$here/VERSION")"
rm -rf "$LIB/venv"
install -d -m 0755 "$LIB"
python3 -m venv "$LIB/venv"
"$LIB/venv/bin/pip" install --quiet --no-index --find-links "$here/wheels" \
	--require-hashes -r "$here/requirements.lock"
"$LIB/venv/bin/pip" install --quiet --no-index --no-deps "$here"/wheels/wiki-*.whl
install -m 0644 "$here/VERSION" "$LIB/VERSION"
# The look this container keeps: the updater refuses a release whose lock differs.
install -m 0644 "$here/look.lock" "$LIB/look.lock"
# Relative, so it means the same from inside and outside the image.
ln -sfn "../lib/$APP/venv/bin/wiki" /usr/local/bin/wiki

# --- Helpers and units ---------------------------------------------------------------
install -m 0755 "$here/deploy/wiki-update" /usr/local/sbin/wiki-update
install -m 0755 "$here/deploy/wiki-tls" /usr/local/sbin/wiki-tls
install -m 0755 "$here/deploy/wiki-motd" /usr/local/sbin/wiki-motd
for unit in wiki.service wiki-worker.service wiki-backup.service wiki-backup.timer \
	wiki-update.service wiki-update.timer wiki-update.path wiki-motd.service \
	wiki-sync.service wiki-sync.timer; do
	install -m 0644 "$here/deploy/$unit" "/etc/systemd/system/$unit"
done
systemctl enable wiki.service wiki-worker.service wiki-backup.timer wiki-update.timer \
	wiki-update.path wiki-motd.service wiki-sync.timer >/dev/null 2>&1 || log "could not enable the units (no systemd here?)"

# --- Where updates come from: root's file, never the wiki's -----------------------------
if [ -n "${WIKI_UPDATE_REPO:-}" ] || [ ! -s "$ETC/update-repo" ]; then
	echo "${WIKI_UPDATE_REPO:-mastifdogo/Wiki}" >"$ETC/update-repo"
	chmod 0644 "$ETC/update-repo"
fi

# --- Settings: only the starting text. First boot copies it to /etc/wiki/wiki.env
# (0640 root:wiki), so no settings file ships in an image. ------------------------------
install -d -m 0755 "/usr/local/share/$APP"
cat >"/usr/local/share/$APP/wiki.env.example" <<'ENV'
# Settings for the wiki. Readable by root and the wiki only (0640 root:wiki).
# After changing anything here:  systemctl restart wiki wiki-worker

# Names and addresses this wiki's certificate covers. Filled in at first boot.
# Add one with:  wiki-tls add-name NAME
TLS_NAMES=

# Reading recipe photos with Claude. Empty: photos wait, typing recipes in works.
# The key and the cap are easier set on the Settings page in the browser; what is
# saved there is used instead of these two lines.
ANTHROPIC_API_KEY=
RECIPE_MODEL=claude-sonnet-5-5
RECIPE_SPEND_CAP_USD=10
RECIPE_PRICE_INPUT_PER_MTOK=2
RECIPE_PRICE_OUTPUT_PER_MTOK=10

# DMS: connect on the Settings page or with `wiki connect`. The address
# and token are saved in /etc/wiki/docwiki/connect.env (the wiki's user only),
# its root certificate here:
DMS_CA=/etc/wiki/docwiki/docwiki-ca.crt
ENV
chmod 0644 "/usr/local/share/$APP/wiki.env.example"
# A container already set up (first boot has filled TLS_NAMES): Caddy's
# configuration is rewritten by this release's wiki-tls, and a Caddy that had
# stopped (it could not open a port, say) starts again.
if [ -d /run/systemd/system ] && grep -Eq '^TLS_NAMES=.+' "$ETC/$APP.env" 2>/dev/null; then
	/usr/local/sbin/wiki-tls render || log "WARNING: Caddy's configuration could not be rewritten"
	systemctl is-active --quiet caddy || systemctl restart caddy || log "WARNING: Caddy did not start: journalctl -u caddy"
fi
# A manual install on a machine that is not a container made from the template:
#   install -m 0640 -g wiki /usr/local/share/wiki/wiki.env.example /etc/wiki/wiki.env
log "installed"
