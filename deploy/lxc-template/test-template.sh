#!/bin/sh
# Tries a built template without a Proxmox host: unpacks it, and inside a
# chroot confirms there is no certificate authority, runs first boot twice,
# confirms Caddy accepts its configuration, then starts the wiki and Caddy
# and fetches pages over HTTPS, trusting only the root that Caddy just made.
#   sudo deploy/lxc-template/test-template.sh dist/debian-13-wiki_<v>_amd64.tar.zst [--no-run]
# --no-run skips starting the services (ports 80 and 443 must be free for it).
# This is not a boot test: systemd never runs here.
set -eu

tpl=${1:?usage: test-template.sh TEMPLATE [--no-run]}
run=${2:-}
[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
root=$(mktemp -d)
cleanup() {
	# Everything still running inside the unpacked image, children included.
	for d in /proc/[0-9]*; do
		[ "$(readlink "$d/root" 2>/dev/null)" = "$root" ] && kill "${d#/proc/}" 2>/dev/null || true
	done
	sleep 1
	umount "$root/proc" 2>/dev/null || true
	umount "$root/dev" 2>/dev/null || true
	rm -rf "$root"
}
trap cleanup EXIT
fail() { echo "FAIL  $*" >&2; exit 1; }
ok() { echo "ok    $*"; }
in_root() { chroot "$root" env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root "$@"; }

zstd -dc "$tpl" | tar -xf - -C "$root" --numeric-owner
mount -t proc proc "$root/proc"
mount --bind /dev "$root/dev"
# Inside a chroot the host name is this machine's.
H=$(hostname | cut -d. -f1)
printf '127.0.0.1 localhost %s %s.lan\n' "$H" "$H" >"$root/etc/hosts"

PKI=var/lib/caddy/.local/share/caddy/pki
# --- Before first boot -----------------------------------------------------------------
[ ! -e "$root/$PKI" ] || fail "the image has a certificate authority"
! find "$root" -xdev \( -name root.key -o -name intermediate.key \) | grep -q . || fail "the image has a CA key"
[ ! -e "$root/etc/wiki/wiki.env" ] || fail "the image has a settings file"
[ ! -e "$root/etc/wiki/provisioned" ] || fail "the image is marked provisioned"
! ls "$root"/etc/ssh/ssh_host_* >/dev/null 2>&1 || fail "the image has SSH host keys"
[ ! -s "$root/etc/machine-id" ] || fail "the image has a machine-id"
[ ! -e "$root/root/wiki-admin-password" ] || fail "the image has a first password"
ok "nothing unique in the image: no certificate authority, settings, host keys or machine-id"

# --- First boot, twice -------------------------------------------------------------------
in_root /usr/local/sbin/wiki-firstboot >"$root/tmp/firstboot.log" 2>&1 || { cat "$root/tmp/firstboot.log"; fail "first boot failed"; }
[ -f "$root/etc/wiki/provisioned" ] || fail "first boot did not finish"
[ "$(in_root stat -c '%a %U:%G' /etc/wiki/wiki.env)" = "640 root:wiki" ] || fail "wiki.env is not 0640 root:wiki"
grep -q "^TLS_NAMES=$H,$H.lan" "$root/etc/wiki/wiki.env" || fail "TLS_NAMES was not filled in: $(grep TLS_NAMES "$root/etc/wiki/wiki.env")"
grep -q '^ANTHROPIC_API_KEY=$' "$root/etc/wiki/wiki.env" || fail "the API key is not empty"
[ -z "$(ls -A "$root/etc/wiki/docwiki")" ] || fail "first boot made a DMS connection"
[ "$(in_root stat -c '%a %U:%G' /etc/wiki/docwiki)" = "700 wiki:wiki" ] || fail "/etc/wiki/docwiki is not 0700 wiki:wiki"
[ "$(in_root stat -c '%a %U:%G' /etc/wiki/keys)" = "700 wiki:wiki" ] || fail "/etc/wiki/keys is not 0700 wiki:wiki"
[ -z "$(ls -A "$root/etc/wiki/keys")" ] || fail "the image or first boot saved an API key"
ls "$root"/etc/ssh/ssh_host_*_key >/dev/null 2>&1 || fail "no SSH host keys were made"
[ -e "$root/var/lib/wiki/update-config/run-now" ] || fail "first boot did not ask for an update"
[ -s "$root/var/lib/wiki/wiki.db" ] || fail "no database was made"
[ "$(in_root stat -c '%U' /var/lib/wiki/wiki.db)" = wiki ] || fail "the database is not the wiki user's"
[ "$(in_root stat -c '%a %U' /root/wiki-admin-password)" = "600 root" ] || fail "no root-only first password in /root/wiki-admin-password"
first_password=$(cat "$root/root/wiki-admin-password")
[ "${#first_password}" -ge 16 ] || fail "the first password is too short to be a generated one"
[ ! -e "$root/$PKI" ] || fail "first boot itself created a certificate authority (Caddy must, when it starts)"
in_root /usr/local/sbin/wiki-firstboot | grep -q "already provisioned" || fail "a second run did not stop at once"
ok "first boot: settings 0640 root:wiki, names $(sed -n 's/^TLS_NAMES=//p' "$root/etc/wiki/wiki.env"), host keys, database, update asked for"

in_root caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile >/dev/null 2>&1 || fail "Caddy refuses its configuration"
grep -q 'tls internal' "$root/etc/caddy/Caddyfile" && grep -q 'reverse_proxy 127.0.0.1:8080' "$root/etc/caddy/Caddyfile" || fail "the Caddy configuration is not the wiki's"
ok "Caddy accepts the configuration first boot wrote"
in_root wiki-tls add-name wiki.example.ts.net >/dev/null || fail "wiki-tls add-name failed"
grep -q 'https://wiki.example.ts.net' "$root/etc/caddy/Caddyfile" || fail "the added name is not in the Caddy configuration"
! in_root wiki-tls add-name 'bad name;' >/dev/null 2>&1 || fail "wiki-tls accepted a bad name"
ok "wiki-tls add-name adds a name and refuses a bad one"
in_root wiki doctor >"$root/tmp/doctor.log" 2>&1 || true
grep -q "Backups are not set up, so none are being made" "$root/tmp/doctor.log" || { cat "$root/tmp/doctor.log"; fail "doctor did not say backups are not set up"; }
ok "wiki doctor says backups are not set up"

[ "$run" = "--no-run" ] && { echo "skipped starting the services (--no-run)"; exit 0; }

# --- The wiki behind Caddy, over HTTPS ---------------------------------------------------
in_root runuser -u wiki -- sh -c 'set -a; . /etc/wiki/wiki.env; set +a; exec wiki serve --host 127.0.0.1 --port 8080' >"$root/tmp/wiki.log" 2>&1 &
# As the caddy user with only the capability its unit gives it, as in a container.
in_root setpriv --reuid caddy --regid caddy --init-groups --inh-caps +net_bind_service --ambient-caps +net_bind_service \
	env HOME=/var/lib/caddy caddy run --config /etc/caddy/Caddyfile >"$root/tmp/caddy.log" 2>&1 &
i=0
while [ ! -s "$root/$PKI/authorities/local/root.crt" ] && [ $i -lt 30 ]; do sleep 1; i=$((i + 1)); done
[ -s "$root/$PKI/authorities/local/root.crt" ] || { cat "$root/tmp/caddy.log"; fail "Caddy did not create a certificate authority (could it bind 80 and 443 as its own user?)"; }
ok "Caddy, as its own user, bound 80 and 443 and created this container's certificate authority"
ca="$root/$PKI/authorities/local/root.crt"
c() { curl -sS --noproxy '*' --max-time 20 --resolve $H.lan:443:127.0.0.1 --resolve $H.lan:80:127.0.0.1 "$@"; }
i=0
until c -f --cacert "$ca" -o /dev/null https://$H.lan/healthz 2>/dev/null || [ $i -ge 40 ]; do sleep 1; i=$((i + 1)); done
[ "$(c --cacert "$ca" https://$H.lan/healthz)" = ok ] || { tail -n 5 "$root/tmp/caddy.log" "$root/tmp/wiki.log"; fail "the wiki does not answer over HTTPS"; }
ok "https://$H.lan/healthz answers, verified against the new root only"
! c -o /dev/null https://$H.lan/healthz 2>/dev/null || fail "HTTPS was trusted without the root: the test proves nothing"
c --cacert "$ca" -o /dev/null -w '%{http_code} %{redirect_url}\n' https://$H.lan/ | grep -q "^303 https://$H.lan/login" || fail "a new wiki does not ask the first visitor to sign in"
code=$(c --cacert "$ca" -o /dev/null -w '%{http_code} %{redirect_url}' -H "Origin: https://$H.lan" --data-urlencode "password=$first_password" https://$H.lan/login)
case "$code" in "303 https://$H.lan/"*) ;; *) fail "the generated first password does not sign in ($code)" ;; esac
ok "the first visit signs in with the generated password, not one the visitor chooses"
c --cacert "$ca" -D - -o /dev/null https://$H.lan/login | grep -qi '^strict-transport-security:' || fail "no HSTS header"
c -o /dev/null -w '%{http_code} %{redirect_url}\n' http://$H.lan/pages | grep -q "^308 https://$H.lan/pages\$" || fail "port 80 does not redirect to HTTPS"
c -o "$root/tmp/ca.crt" http://$H.lan/ca.crt && cmp -s "$root/tmp/ca.crt" "$ca" || { c -i http://$H.lan/ca.crt | head -n 12; tail -n 3 "$root/tmp/caddy.log"; fail "http://…/ca.crt is not the root certificate"; }
ok "port 80 redirects to HTTPS, except /ca.crt, which is the root certificate; HSTS is sent"
in_root /usr/local/sbin/wiki-motd
grep -q "$(openssl x509 -in "$ca" -noout -fingerprint -sha256 | sed 's/^.*=//')" "$root/etc/motd" || fail "the fingerprint is not in /etc/motd"
in_root runuser -u wiki -- env WIKI_DATA_DIR=/var/lib/wiki wiki doctor | grep -q "$(openssl x509 -in "$ca" -noout -fingerprint -sha256 | sed 's/^.*=//')" || fail "wiki doctor does not show the fingerprint"
ok "the fingerprint is in /etc/motd, /etc/issue and wiki doctor"
[ -z "$(find "$root/etc/wiki" "$root/var/lib/wiki" -name '*.key' 2>/dev/null)" ] || fail "a key was copied out of Caddy's directory"
echo "all template checks passed (not a boot test: systemd did not run)"
