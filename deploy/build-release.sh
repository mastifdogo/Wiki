#!/bin/sh
# Builds the release tarball: the wiki as a wheel, every dependency as a
# wheel checked against requirements.lock's hashes, and the deploy scripts.
#   sh deploy/build-release.sh v1.2.3   →   dist/wiki-v1.2.3-linux-amd64.tar.gz
# Nothing is downloaded when it is installed. The wheels are for Debian 13's
# Python (3.13) on amd64.
set -eu

VERSION=${1:?usage: build-release.sh VERSION}
PYVER=313
cd "$(dirname "$0")/.."
# The wiki's look and its web server are locked: only the admin pages may change.
python3 tools/look_lock.py
name="wiki-$VERSION-linux-amd64"
out="dist/$name"
rm -rf "$out" "dist/$name.tar.gz"
mkdir -p "$out/wheels" "$out/deploy"

python3 -m pip download --quiet --only-binary=:all: --require-hashes -r requirements.lock \
	--dest "$out/wheels" --python-version "$PYVER" --implementation cp --abi "cp$PYVER" --abi abi3 --abi none \
	--platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 --platform manylinux2014_x86_64 --platform any
python3 -m pip wheel --quiet --no-deps --wheel-dir "$out/wheels" .
ls "$out"/wheels/wiki-*.whl >/dev/null

cp requirements.lock "$out/"
cp deploy/look.lock "$out/look.lock"
echo "$VERSION" >"$out/VERSION"
for f in install.sh caddy-install.sh wiki-update wiki-tls wiki-motd wiki.service wiki-worker.service \
	wiki-backup.service wiki-backup.timer wiki-update.service wiki-update.timer \
	wiki-update.path wiki-motd.service wiki-sync.service wiki-sync.timer; do
	cp "deploy/$f" "$out/deploy/"
done
tar -czf "dist/$name.tar.gz" -C dist --owner=0 --group=0 "$name"
rm -rf "$out"
echo "dist/$name.tar.gz"
