#!/usr/bin/env bash
# Builds the wiki's Proxmox LXC template (rootfs .tar.zst): Debian with the
# wiki, its worker, the updater and Caddy as the HTTPS front end.
#
# Run as root on Debian or Ubuntu (a Proxmox host works too):
#   apt install mmdebstrap zstd
#   sh deploy/build-release.sh v1.2.3
#   sudo deploy/lxc-template/build-lxc-template.sh --release dist/wiki-v1.2.3-linux-amd64.tar.gz
#
# The template holds nothing unique or secret: no SSH host keys, no
# machine-id, no hostname, no token, no API key, and no certificate authority.
# Caddy creates the certificate authority in each container the first time it
# starts there; the build fails if one is found in the image.
set -euo pipefail

# --- APP: change these ------------------------------------------------------------
APP=wiki                        # lowercase; names the template, units and paths
APP_USER_UID=990                # fixed, so a host directory can be chown'ed for it (100000 + this)
# Packages the container needs. --variant=apt installs almost nothing, so list
# everything, including what a person notices only when it is missing:
#   systemd-sysv  init          login     the console's login prompt (not default from Debian 13)
#   dbus          systemctl     iproute2, ifupdown, isc-dhcp-client   Proxmox's network setup
PACKAGES=(systemd-sysv dbus login iproute2 iputils-ping ifupdown isc-dhcp-client openssh-server ca-certificates curl less nano procps tzdata
	python3 python3-venv   # the wiki runs in its own virtualenv on Debian's Python
	openssl                # prints the certificate's fingerprint (Caddy: deploy/caddy-install.sh)
	poppler-utils          # pdftoppm: PDF recipes become page images
	util-linux)            # runuser, mountpoint
# Units to enable in the image.
UNITS=("$APP-firstboot.service" "$APP.service" "$APP-worker.service" "$APP-backup.timer" "$APP-update.timer" "$APP-update.path" "$APP-motd.service" caddy.service)
# With the updater (references/updates.md), add: "$APP-update.timer" "$APP-update.path"
# Files that must exist in the finished image; the build fails if one is missing.
REQUIRE=(usr/bin/login sbin/init "usr/local/bin/$APP" "usr/local/sbin/$APP-firstboot"
	"usr/local/sbin/$APP-update" "etc/$APP/update-repo" "usr/local/sbin/$APP-tls" "usr/local/sbin/$APP-motd"
	"usr/local/share/$APP/wiki.env.example" usr/bin/caddy "usr/local/share/$APP/caddy-install.sh" usr/bin/pdftoppm usr/bin/openssl usr/bin/curl usr/sbin/runuser
	etc/ssl/certs/ca-certificates.crt)
# With the updater, add: "usr/local/sbin/$APP-update" "etc/$APP/update-repo"
# 1 if the application's installer downloads anything (a voice model, a
# runtime): the image then gets name resolution while the installer runs.
INSTALL_NEEDS_NETWORK=0
# A command run inside the finished image, as the service user, that proves
# the application really works there (see pitfall 12). Empty for none, e.g.
#   SMOKE_TEST="/usr/local/bin/$APP --version"
SMOKE_TEST='wiki --version; export WIKI_DATA_DIR=/tmp/smoke; wiki migrate; wiki doctor; pdftoppm -v; /usr/local/lib/wiki/venv/bin/python -c "import anthropic, PIL, fastapi, uvicorn"'
# ------------------------------------------------------------------------------------

SUITE=trixie # Debian 13
ARCH=amd64
MIRROR=https://deb.debian.org/debian
OUT_DIR=""
RELEASE=""
VERSION=""

usage() {
	cat <<USAGE
Usage: $0 --release FILE [options]

  --release FILE   the application's release tarball (one top-level directory with deploy/install.sh)
  --suite NAME     Debian release to build on (default: $SUITE)
  --arch ARCH      amd64 (default) or arm64; must match the release
  --mirror URL     Debian mirror (default: $MIRROR)
  --version V      version in the file name (default: from the tarball's name)
  --out DIR        output directory (default: ./dist)
USAGE
}
die() { echo "ERROR: $*" >&2; exit 1; }
log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

while [ $# -gt 0 ]; do
	case "$1" in
	--release) RELEASE=${2:?}; shift ;;
	--suite) SUITE=${2:?}; shift ;;
	--arch) ARCH=${2:?}; shift ;;
	--mirror) MIRROR=${2:?}; shift ;;
	--version) VERSION=${2:?}; shift ;;
	--out) OUT_DIR=${2:?}; shift ;;
	-h | --help) usage; exit 0 ;;
	*) usage >&2; die "unknown option: $1" ;;
	esac
	shift
done

[ "$(id -u)" -eq 0 ] || die "run as root (mmdebstrap runs the install inside the image)"
command -v mmdebstrap >/dev/null || die "mmdebstrap not found: apt install mmdebstrap zstd"
command -v zstd >/dev/null || die "zstd not found: apt install zstd"
[ -f "$RELEASE" ] || die "--release FILE is required"
case "$SUITE" in
trixie) OS_VERSION=13 ;;
*) die "unsupported --suite $SUITE (add its version number here once it has been tested)" ;;
esac
case "$ARCH" in amd64 | arm64) ;; *) die "unsupported --arch $ARCH" ;; esac

here=$(cd "$(dirname "$0")" && pwd)
OUT_DIR=${OUT_DIR:-$PWD/dist}
[ -n "$VERSION" ] || VERSION=$(basename "$RELEASE" | sed -n "s/^$APP-\(.*\)-linux-.*$/\1/p")
[ -n "$VERSION" ] || die "can't tell the version from $RELEASE; pass --version"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
stage="$work/release"
mkdir -p "$stage"
tar -xzf "$RELEASE" -C "$stage" --strip-components=1
[ -f "$stage/deploy/install.sh" ] || die "$RELEASE has no deploy/install.sh"
for f in "$APP-firstboot.sh" "$APP-firstboot.service" "$APP-after-firstboot.conf"; do
	[ -f "$here/$f" ] || die "missing $here/$f"
	cp "$here/$f" "$work/"
done

# Sources name Debian's keyring explicitly, so the build works on any host:
# apt on an Ubuntu machine doesn't trust Debian's keys by default, and an
# old keyring doesn't know a new release's. The keyring package also goes in
# the image so the same path resolves inside containers.
keyring=/usr/share/keyrings/debian-archive-keyring.gpg
[ -s "$keyring" ] || die "$keyring not found on this machine: apt install debian-archive-keyring (from the release being built)"
sources=(
	"deb [signed-by=$keyring] $MIRROR $SUITE main"
	"deb [signed-by=$keyring] $MIRROR $SUITE-updates main"
	"deb [signed-by=$keyring] https://security.debian.org/debian-security $SUITE-security main"
)
pkg_list=$(IFS=,; echo "${PACKAGES[*]},debian-archive-keyring")

name="debian-$OS_VERSION-${APP}_${VERSION}_$ARCH.tar.zst"
mkdir -p "$OUT_DIR"
output="$OUT_DIR/$name"

if [ -n "$SMOKE_TEST" ]; then printf 'set -eu\ncd /tmp\n%s\n' "$SMOKE_TEST" >"$work/smoke.sh"; fi

# --- In-image customisation (runs on the build host; $1 is the image's root) ------
cat >"$work/customize.sh" <<CUSTOMIZE
#!/bin/sh
set -eu
root=\$1
in_root() { chroot "\$root" env DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 "\$@"; }
# Checked from inside the image: a symlink with an absolute target would
# otherwise be followed on this machine and look missing (pitfall 13).
need() { in_root test -e "/\$1" || { echo "the image is missing /\$1" >&2; exit 1; }; }
net_on() { made_resolv=0; if [ ! -s "\$root/etc/resolv.conf" ]; then cp /etc/resolv.conf "\$root/etc/resolv.conf"; made_resolv=1; fi; }
net_off() { if [ "\$made_resolv" = 1 ]; then rm -f "\$root/etc/resolv.conf"; fi; }

mkdir -p "\$root/opt/$APP-release"
cp -R "$stage/." "\$root/opt/$APP-release/"

# Caddy: the Caddy project's own package, pinned by version and SHA-256
# (deploy/caddy-install.sh), not Debian's older one. Installed here with the
# network on, so the installer finds it.
net_on
in_root sh /opt/$APP-release/deploy/caddy-install.sh
net_off

# The application, installed by its own installer (the one a manual install uses).
if [ "$INSTALL_NEEDS_NETWORK" = 1 ]; then net_on; fi
in_root env APP_UID=$APP_USER_UID sh /opt/$APP-release/deploy/install.sh >/dev/null
if [ "$INSTALL_NEEDS_NETWORK" = 1 ]; then net_off; fi
rm -rf "\$root/opt/$APP-release"

# First-boot provisioning, and the application waits for it.
install -m 0755 "$work/$APP-firstboot.sh" "\$root/usr/local/sbin/$APP-firstboot"
install -m 0644 "$work/$APP-firstboot.service" "\$root/etc/systemd/system/$APP-firstboot.service"
for unit in $APP.service $APP-worker.service caddy.service; do
	install -d "\$root/etc/systemd/system/\$unit.d"
	install -m 0644 "$work/$APP-after-firstboot.conf" "\$root/etc/systemd/system/\$unit.d/firstboot.conf"
done

# Caddy: no configuration and no certificate authority in the image. First
# boot writes the configuration; Caddy then makes that container's own CA.
in_root systemctl stop caddy >/dev/null 2>&1 || true
cat >"\$root/etc/caddy/Caddyfile" <<'CADDYFILE'
# Replaced at first boot by wiki-tls (see /etc/wiki/wiki.env, TLS_NAMES).
{
	admin off
	auto_https off
}
http:// {
	respond "The wiki's first-boot setup has not finished: systemctl status wiki-firstboot" 503
}
CADDYFILE
in_root sh /usr/local/share/$APP/caddy-install.sh --check || { echo "the image does not have the pinned Caddy" >&2; exit 1; }
rm -rf "\$root/var/lib/caddy/.local" "\$root/var/lib/caddy/.config" "\$root/root/.local/share/caddy"
if find "\$root" -xdev \\( -path "\$root/proc" -o -path "\$root/sys" \\) -prune -o \\( -path '*/pki/authorities/*' -o -name 'root.key' -o -name 'intermediate.key' \\) -print | grep -q .; then
	echo "the image contains a Caddy certificate authority" >&2; exit 1
fi
# No settings file, DMS connection, database or provisioned mark in the image.
[ ! -e "\$root/etc/$APP/$APP.env" ] || { echo "the image has a settings file" >&2; exit 1; }
if grep -Eq '^(ANTHROPIC_API_KEY|DMS_TOKEN|DMS_URL|DOCWIKI_TOKEN|DOCWIKI_URL)=.+' "\$root/usr/local/share/$APP/wiki.env.example"; then echo "the settings template holds a key" >&2; exit 1; fi
[ -z "\$(ls -A "\$root/etc/$APP/docwiki" 2>/dev/null)" ] || { echo "the image has a DMS connection" >&2; exit 1; }
[ -z "\$(ls -A "\$root/etc/$APP/keys" 2>/dev/null)" ] || { echo "the image has a saved API key" >&2; exit 1; }
[ ! -e "\$root/etc/$APP/provisioned" ] || { echo "the image is marked as provisioned" >&2; exit 1; }
[ ! -e "\$root/var/lib/$APP/wiki.db" ] || { echo "the image has a database" >&2; exit 1; }
[ ! -e "\$root/root/$APP-admin-password" ] || { echo "the image has a first password" >&2; exit 1; }
[ "\$(in_root id -u $APP)" = "$APP_USER_UID" ] || { echo "the $APP user does not have UID $APP_USER_UID" >&2; exit 1; }
in_root systemctl enable ${UNITS[*]} >/dev/null 2>&1

cat >"\$root/etc/motd" <<'MOTD'

  $APP: first-boot setup has not finished yet.
  Check:  systemctl status $APP-firstboot

MOTD

# What a person finds missing only on their own server: check it now.
for f in ${REQUIRE[*]}; do need "\$f"; done
for u in ${UNITS[*]}; do
	in_root systemctl is-enabled "\$u" >/dev/null || { echo "\$u is not enabled in the image" >&2; exit 1; }
done
# And that it runs: the same binary, user and libraries the container will have.
if [ -s "$work/smoke.sh" ]; then
	install -m 0755 "$work/smoke.sh" "\$root/tmp/smoke.sh"
	in_root runuser -u $APP -- sh /tmp/smoke.sh || { echo "the smoke test failed inside the image" >&2; exit 1; }
	rm -rf "\$root"/tmp/* "\$root"/tmp/.[!.]* 2>/dev/null || true
fi

# Nothing that must be unique per container, and no caches.
rm -f "\$root"/etc/ssh/ssh_host_*
: >"\$root/etc/machine-id"
rm -f "\$root/var/lib/dbus/machine-id" "\$root/etc/hostname"
rm -rf "\$root"/var/lib/apt/lists/* "\$root"/var/cache/apt/*.bin "\$root"/var/cache/apt/archives/*.deb
find "\$root/var/log" -type f -exec truncate -s 0 {} +
rm -rf "\$root"/tmp/* "\$root"/var/tmp/* "\$root/root/.bash_history"
CUSTOMIZE
chmod +x "$work/customize.sh"

log "building $name ($APP $VERSION on Debian $OS_VERSION, $ARCH)"
mmdebstrap \
	--variant=apt \
	--architectures="$ARCH" \
	--include="$pkg_list" \
	--skip=output/dev \
	--dpkgopt='path-exclude=/usr/share/man/*' \
	--dpkgopt='path-exclude=/usr/share/doc/*' \
	--dpkgopt='path-include=/usr/share/doc/*/copyright' \
	--dpkgopt='path-exclude=/usr/share/locale/*' \
	--dpkgopt='path-include=/usr/share/locale/locale.alias' \
	--customize-hook="$work/customize.sh \"\$1\"" \
	"$SUITE" "$output" "${sources[@]}"

log "template written: $output ($(du -h "$output" | cut -f1))"
cat <<NEXT

Check it:    python3 deploy/lxc-template/check-template.py $output --require usr/local/bin/wiki
             sudo deploy/lxc-template/test-template.sh $output
Use it:      copy to /var/lib/vz/template/cache/ on the Proxmox host, then
             Create CT > Template: $name  (unprivileged, nesting on)
NEXT
