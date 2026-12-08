# make test                    the Python and JavaScript tests
# make e2e                     the capture app in a headless browser
# make release VERSION=v1.2.3  dist/wiki-v1.2.3-linux-amd64.tar.gz
# make template VERSION=v1.2.3 the Proxmox LXC template (needs root, mmdebstrap, zstd)
VERSION ?= v0.0.0-dev

.PHONY: test e2e release template
test:
	python3 -m pytest -q
	node --test tests/js/*.test.mjs

# The capture app in a real browser (needs Playwright's Chromium).
e2e:
	node tests/e2e/capture.e2e.cjs

release:
	sh deploy/build-release.sh $(VERSION)

template: release
	deploy/lxc-template/build-lxc-template.sh --version $(VERSION) --release dist/wiki-$(VERSION)-linux-amd64.tar.gz
	python3 deploy/lxc-template/check-template.py dist/debian-13-wiki_$(VERSION)_amd64.tar.zst --require usr/local/bin/wiki
	deploy/lxc-template/test-template.sh dist/debian-13-wiki_$(VERSION)_amd64.tar.zst
