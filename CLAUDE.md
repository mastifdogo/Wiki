# Working on the wiki

## Updates change only the admin pages' look

The wiki's look and its web server keep their finish across every update.
Only the admin pages (Settings with its Backups, DMS and Change password
pages, Updates, and first setup) may be restyled.

- Admin styling goes in `wiki/static/admin.css`, which `base.html` loads only
  on those pages (they set `section` to `settings`, `updates` or `setup`, and
  the body gets `class="admin"`). Scope rules under `body.admin`.
- Admin pages use the skill's frame: a full-width window with a title bar
  and Close (`base.html`'s admin branch), Settings as a row of tabs
  (`_settings_tabs.html`; Updates is one, at `/settings/updates`). The rest of
  the wiki keeps its own window with the search bar: don't move it onto the
  admin frame.
- Locked, listed with their SHA-256 in `deploy/look.lock`: `app.css`,
  `wiki.css`, `theme.js`, the capture app's stylesheet, icons and manifest,
  and `deploy/wiki-tls` (Caddy's configuration). Don't edit them. A new feature
  on the wiki's own pages uses the classes those files already have.
- No `<style>` blocks or `style=` attributes in templates: the lock can't see them.
- `python3 tools/look_lock.py` checks the lock. Tests, CI and
  `deploy/build-release.sh` run it, and a container's updater refuses a
  release whose lock differs from the installed one, unless root runs
  `wiki-update --accept-look` in the container.
- Only when Marcus asks for the wiki's or the web server's look itself to
  change: make the change, run `python3 tools/look_lock.py --write`, commit
  the new lock with it, and tell Marcus each container needs
  `wiki-update --accept-look` to take that release.
