# Publications page updater

`update_publications.py` rebuilds `martins-filho-publications.html` from

* **INSPIRE-HEP** (author 2066938): the list of papers, journal references, DOIs, thesis record and **citation counts** (per paper, total, h-index);
* **arXiv** (the papers of https://arxiv.org/search/?searchtype=author&query=Martins-Filho%2C+S): titles, author lists, comments ("submitted to …"), journal-ref, primary category, and any preprint that INSPIRE has not harvested yet.

Python 3.8+ standard library only, nothing to install.

## Run it

```bash
python3 update_publications.py                 # rewrites martins-filho-publications.html
python3 update_publications.py --dry-run       # only report what would change
python3 update_publications.py --group-by publication   # year headings by journal year
python3 update_publications.py --out index.html
```

It keeps the style of the existing page (its `<style>` block is reused; with no page yet it uses the same style built in), prints `+ new:` / `- gone:` lines,
and leaves the page untouched when nothing changed, when INSPIRE cannot be reached, or when the new list is
much shorter than the current one (`--force` overrides that last check). If arXiv is down it carries on with INSPIRE alone.

Optional: `export PUBS_CONTACT_EMAIL="you@…"` puts a contact address in the User-Agent, as arXiv asks of API users.

## Manual corrections: `overrides.json`

Keyed by arXiv id (or INSPIRE record number); keys `title`, `venue`, `tag`, `doi`, `hide`:

```json
{"2605.17817": {"venue": "Honorable mention, Gravity Research Foundation 2026 Essay Awards"},
 "1234.56789": {"hide": true}}
```

## Make it update itself

**GitHub (page in a repo / GitHub Pages):** copy `.github/workflows/update-publications.yml` into the repo.
It runs every Monday (and on demand from the Actions tab) and commits the page only if it changed.
Optionally add a repository secret `PUBS_CONTACT_EMAIL`.

**Any Linux/Mac machine (cron):** `crontab -e` and add

```
17 6 * * 1  cd /path/to/site && /usr/bin/python3 update_publications.py >> update.log 2>&1
```
