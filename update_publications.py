#!/usr/bin/env python3
"""
update_publications.py
Regenerates the publications page from INSPIRE-HEP (list, journal data, citations)
and arXiv (comments, journal-ref, preprints not yet on INSPIRE).

Only the Python 3 standard library is used.

    python3 update_publications.py                      # writes martins-filho-publications.html
    python3 update_publications.py --out index.html     # other file name
    python3 update_publications.py --dry-run            # show what would change
    python3 update_publications.py --group-by publication

arXiv asks API clients to identify themselves; set a contact address once with
    export PUBS_CONTACT_EMAIL="you@example.org"
(it is only sent in the User-Agent header).

Manual corrections go in overrides.json (same folder), keyed by arXiv id, e.g.
    {"2605.17817": {"venue": "Honorable mention, Gravity Research Foundation 2026 Essay Awards"},
     "2504.04666": {"venue": "Universidade de São Paulo (2025)", "tag": "PhD thesis"},
     "xxxx.xxxxx": {"hide": true}}
Allowed keys: title, venue, tag, doi, hide.
"""
import argparse
import datetime
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# ----------------------------------------------------------------------------- settings
INSPIRE_AUTHOR_RECID = "2066938"
DISPLAY_NAME = "S. Martins-Filho"
AFFILIATION = "Instituto de Física Teórica, UNESP — São Paulo, Brazil"
RESEARCH = ("QFT · QFT at finite temperature · gauge theories · first-order gauge theories · "
            "gravity · Batalin-Vilkovisky formalism · renormalization · background field method")
# arXiv: same set as https://arxiv.org/search/?searchtype=author&query=Martins-Filho%2C+S
# (the API is queried by surname, then only authors matching SELF_RE, i.e. "S. Martins-Filho", are kept)
ARXIV_AUTHOR_QUERY = 'au:"Martins-Filho" OR au:Martins_Filho'

ARXIV_LIST_URL = "https://arxiv.org/search/?searchtype=author&query=Martins-Filho%2C+S"
# the author's own name, as it appears on arXiv/INSPIRE (other Martins-Filhos must NOT match)
SELF_RE = re.compile(r"\bS(?:\.|érgio|ergio)?\s*Martins[- ]?Filho\b|\bMartins[- ]?Filho,\s*S(?:\.|érgio|ergio)?\b")
# arXiv-only papers (not yet on INSPIRE) are kept only in these categories
ARXIV_CATEGORIES = ("hep-th", "hep-ph", "hep-lat", "gr-qc", "quant-ph", "math-ph", "nucl-th", "physics.")
FOOTER_ADDRESS = ("Instituto de Física Teórica, UNESP — Rua Dr. Bento Teobaldo Ferraz, 271, "
                  "São Paulo, SP, Brazil")

INSPIRE = "https://inspirehep.net"
ARXIV_API = "https://export.arxiv.org/api/query"
_contact = os.environ.get("PUBS_CONTACT_EMAIL", "").strip()
UA = "publications-page-updater/1.0" + (f" ({_contact})" if _contact else "")

JOURNALS = {                       # INSPIRE short title -> displayed title
    "Phys.Rev.D": "Phys. Rev. D", "Phys.Rev.Lett.": "Phys. Rev. Lett.",
    "Annals Phys.": "Ann. Phys.", "Eur.Phys.J.C": "Eur. Phys. J. C",
    "Can.J.Phys.": "Can. J. Phys.", "Rev.Bras.Ens.Fis.": "Rev. Bras. Ens. Fís.",
    "JHEP": "JHEP", "Class.Quant.Grav.": "Class. Quantum Grav.", "Nucl.Phys.B": "Nucl. Phys. B",
}

# ----------------------------------------------------------------------------- HTTP
def http_get(url, tries=4):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and k < tries - 1:
                time.sleep(6 * (k + 1))          # INSPIRE: 15 requests / 5 s; arXiv: 1 / 3 s
                continue
            raise
        except urllib.error.URLError:
            if k < tries - 1:
                time.sleep(6 * (k + 1))
                continue
            raise

# ----------------------------------------------------------------------------- INSPIRE
LIT_FIELDS = ("control_number,titles,authors.full_name,authors.record,arxiv_eprints,dois,"
              "publication_info,document_type,thesis_info,citation_count,earliest_date")

def inspire_bai(recid):
    data = json.loads(http_get(f"{INSPIRE}/api/authors/{recid}"))
    for i in data.get("metadata", {}).get("ids", []):
        if i.get("schema") == "INSPIRE BAI":
            return i["value"]
    return None

def inspire_records(recid, offline=None):
    if offline:
        return json.load(open(os.path.join(offline, "inspire_literature.json")))["hits"]["hits"]
    bai = inspire_bai(recid)
    q = f"a {bai}" if bai else 'a "Martins-Filho, S"'
    url = f"{INSPIRE}/api/literature?" + urllib.parse.urlencode(
        {"q": q, "size": 250, "sort": "mostrecent", "fields": LIT_FIELDS})
    hits = []
    while url:
        page = json.loads(http_get(url))
        hits += page["hits"]["hits"]
        url = page.get("links", {}).get("next")
    if not bai:   # name search: keep only records linked to this author profile
        ref = f"/authors/{recid}"
        hits = [h for h in hits if any(a.get("record", {}).get("$ref", "").endswith(ref)
                                       for a in h["metadata"].get("authors", []))]
    return hits

# ----------------------------------------------------------------------------- arXiv
NS = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}

def parse_atom(text):
    out = {}
    for e in ET.fromstring(text).findall("a:entry", NS):
        aid = re.sub(r"v\d+$", "", e.findtext("a:id", "", NS).rsplit("/abs/", 1)[-1])
        if not aid:
            continue
        out[aid] = {
            "title": " ".join(e.findtext("a:title", "", NS).split()),
            "authors": [a.findtext("a:name", "", NS).strip() for a in e.findall("a:author", NS)],
            "published": e.findtext("a:published", "", NS)[:10],
            "comment": " ".join((e.findtext("x:comment", "", NS) or "").split()),
            "journal_ref": " ".join((e.findtext("x:journal_ref", "", NS) or "").split()),
            "doi": (e.findtext("x:doi", "", NS) or "").strip(),
            "category": (e.find("x:primary_category", NS).get("term")
                         if e.find("x:primary_category", NS) is not None else ""),
        }
    return out

def arxiv_entries(extra_ids, offline=None):
    if offline:
        return parse_atom(open(os.path.join(offline, "arxiv.xml"), encoding="utf-8").read())
    found = {}
    try:
        found = parse_atom(http_get(ARXIV_API + "?" + urllib.parse.urlencode(
            {"search_query": ARXIV_AUTHOR_QUERY, "start": 0, "max_results": 300,
             "sortBy": "submittedDate", "sortOrder": "descending"})))
        found = {k: v for k, v in found.items()
                 if any(SELF_RE.search(n) for n in v["authors"])
                 and v["category"].startswith(ARXIV_CATEGORIES)}
        missing = [i for i in extra_ids if i not in found]
        if missing:
            time.sleep(3)
            found.update(parse_atom(http_get(ARXIV_API + "?" + urllib.parse.urlencode(
                {"id_list": ",".join(missing), "max_results": len(missing)}))))
    except Exception as err:      # arXiv is only a complement: carry on with INSPIRE alone
        print(f"  warning: arXiv not reachable ({err}); using INSPIRE data only", file=sys.stderr)
    return found

# ----------------------------------------------------------------------------- merging
def journal_name(t):
    return JOURNALS.get(t, re.sub(r"\.(?=[A-Z])", ". ", t))

def format_pubinfo(pi):
    if not pi.get("journal_title"):
        return None
    pages = pi.get("artid") or "–".join(x for x in (pi.get("page_start"), pi.get("page_end")) if x)
    s = journal_name(pi["journal_title"])
    if pi.get("journal_volume"):
        s += f" {pi['journal_volume']}"
    if pages:
        s += f", {pages}"
    if pi.get("year"):
        s += f" ({pi['year']})"
    return s

def tidy_name(n):                            # "F T Brandt", "D.G.C. McKeon" -> "F. T. Brandt", "D. G. C. McKeon"
    n = re.sub(r"\.(?=\S)", ". ", " ".join(n.split()))
    return " ".join(t + "." if re.fullmatch(r"[^\W\d_]", t) else t for t in n.split())

def inspire_name(full):                      # "Brandt, F.T." -> "F. T. Brandt"
    if "," in full:
        last, first = [x.strip() for x in full.split(",", 1)]
        full = f"{first} {last}"
    return tidy_name(full)

def status_from_comment(c, category=""):
    m = re.search(r"\b(submitted|accepted)(?: for publication)?\s+(?:to|in|by)\s+([^,;.()]+)", c, re.I)
    if not m:
        return f"Preprint, {category}" if category else "Preprint"
    where = m.group(2).strip()
    return f"Submitted to {where}" if m.group(1).lower() == "submitted" else f"Accepted in {where}"

def year_of_arxiv_id(aid):
    m = re.match(r"(?:.*/)?(\d{2})(\d{2})(?:\.\d{4,5}|\d{3})$", aid or "")
    if not m:
        return None
    yy = int(m.group(1))
    return (1900 if yy > 90 else 2000) + yy

def merge(hits, arx, overrides, group_by):
    papers, seen = [], set()
    for h in hits:
        md = h["metadata"]
        eprint = (md.get("arxiv_eprints") or [{}])[0]
        aid = eprint.get("value")
        ax = arx.get(aid, {}) if aid else {}
        pubs = [p for p in md.get("publication_info", []) if p.get("journal_title")]
        thesis = "thesis" in md.get("document_type", [])
        venue = format_pubinfo(pubs[0]) if pubs else (ax.get("journal_ref") or None)
        published = bool(venue)
        if not venue and thesis:
            ti = md.get("thesis_info", {})
            inst = ", ".join(i.get("name", "") for i in ti.get("institutions", []))
            venue = f"{inst} ({(ti.get('date') or md.get('earliest_date', ''))[:4]})".strip()
        if not venue:
            venue = status_from_comment(ax.get("comment", ""),
                                        ax.get("category") or (eprint.get("categories") or [""])[0])
        papers.append({
            "arxiv": aid, "recid": md.get("control_number") or h.get("id"),
            "title": ax.get("title") or md.get("titles", [{}])[0].get("title", ""),
            "authors": [tidy_name(a) for a in ax["authors"]] if ax.get("authors") else
                       [inspire_name(a["full_name"]) for a in md.get("authors", [])],
            "venue": venue,
            "doi": (md.get("dois") or [{}])[0].get("value") or ax.get("doi") or None,
            "cites": md.get("citation_count"),
            "tag": "PhD thesis" if thesis else (None if published else "not yet published"),
            "date": ax.get("published") or md.get("earliest_date", ""),
            "pubyear": pubs[0].get("year") if pubs else None,
        })
        if aid:
            seen.add(aid)
    for aid, ax in arx.items():                     # on arXiv, not yet on INSPIRE
        if aid in seen:
            continue
        if not (any(SELF_RE.search(n) for n in ax["authors"])
                and ax.get("category", "").startswith(ARXIV_CATEGORIES)):
            continue                                # another Martins-Filho, or off-topic
        print(f"  note: {aid} is on arXiv but not (yet) on INSPIRE: {ax['title'][:70]}", file=sys.stderr)
        papers.append({"arxiv": aid, "recid": None, "title": ax["title"],
                       "authors": [tidy_name(a) for a in ax["authors"]],
                       "venue": ax["journal_ref"] or status_from_comment(ax["comment"], ax["category"]),
                       "doi": ax["doi"] or None, "cites": None,
                       "tag": None if ax["journal_ref"] else "not yet published",
                       "date": ax["published"], "pubyear": None})
    out = []
    for p in papers:
        o = overrides.get(p["arxiv"] or str(p["recid"]), {})
        if o.get("hide"):
            continue
        for k in ("title", "venue", "tag", "doi"):
            if k in o:
                p[k] = o[k]
        y = year_of_arxiv_id(p["arxiv"])
        yr = (p["pubyear"] or y) if group_by == "publication" else (y or p["pubyear"])
        p["year"] = int(yr or (p["date"] or "0")[:4] or 0)
        out.append(p)
    out.sort(key=lambda p: (p["year"], p["arxiv"] or "", p["date"]), reverse=True)
    return out

# ----------------------------------------------------------------------------- HTML
DEFAULT_CSS = """
  :root{
    --bg: #faf6ec;
    --bg-alt: #f2ecdc;
    --line: #d8cfb8;
    --ink: #211f1a;
    --ink-dim: #6b6252;
    --red: #96271f;
    --blue: #1f4a80;
    --radius: 2px;
  }
  *{box-sizing:border-box;}
  html{scroll-behavior:smooth;}
  body{
    margin:0;
    background:var(--bg);
    color:var(--ink);
    font-family:'IBM Plex Sans', Arial, sans-serif;
    font-size:15px;
    line-height:1.5;
    -webkit-font-smoothing:antialiased;
  }
  a{color:var(--blue); text-decoration:none;}
  a:hover{text-decoration:underline;}
  a:focus-visible{outline:2px solid var(--blue); outline-offset:2px;}

  .wrap{max-width:760px; margin:0 auto; padding:0 24px;}

  header{
    border-bottom:3px solid var(--ink);
    padding:36px 0 22px;
  }
  .masthead{
    display:flex;
    justify-content:space-between;
    align-items:baseline;
    flex-wrap:wrap;
    gap:8px 24px;
  }
  h1.name{
    font-family:'Source Serif 4', Georgia, serif;
    font-weight:700;
    font-size:26px;
    margin:0;
    color:var(--ink);
  }
  .affil{
    font-size:13.5px;
    color:var(--ink-dim);
    margin:6px 0 0;
  }
  .id-links{
    font-family:'IBM Plex Mono', monospace;
    font-size:12.5px;
    display:flex;
    gap:14px;
  }
  .id-links a{color:var(--red);}
  .research-line{
    margin:16px 0 0;
    font-size:13.5px;
    color:var(--ink-dim);
    border-top:1px solid var(--line);
    padding-top:12px;
  }
  .research-line strong{color:var(--ink); font-weight:600;}

  .summary-bar{
    display:flex;
    gap:28px;
    padding:14px 0;
    border-bottom:1px solid var(--line);
    font-family:'IBM Plex Mono', monospace;
    font-size:12.5px;
    color:var(--ink-dim);
    flex-wrap:wrap;
  }
  .summary-bar b{color:var(--ink); font-size:15px; font-family:'IBM Plex Sans', sans-serif; font-weight:600;}

  .listing{padding:8px 0 40px;}
  .year-row{
    font-family:'IBM Plex Mono', monospace;
    font-size:12px;
    color:var(--ink-dim);
    letter-spacing:.06em;
    margin:26px 0 4px;
    padding-bottom:4px;
    border-bottom:1px solid var(--line);
  }
  .listing .year-row:first-child{margin-top:8px;}

  article.pub{
    display:grid;
    grid-template-columns:88px 1fr;
    gap:2px 16px;
    padding:11px 0;
    border-bottom:1px solid var(--line);
  }
  .pub-id{
    font-family:'IBM Plex Mono', monospace;
    font-size:12px;
    color:var(--ink-dim);
    padding-top:2px;
  }
  .pub-id a{color:var(--ink-dim);}
  .pub-id a:hover{color:var(--red);}
  .pub-main{min-width:0;}
  .pub-title{
    font-size:15px;
    font-weight:500;
    color:var(--ink);
    margin:0 0 3px;
    line-height:1.35;
  }
  .pub-title .tag{
    font-family:'IBM Plex Mono', monospace;
    font-size:10.5px;
    letter-spacing:.05em;
    text-transform:uppercase;
    color:var(--red);
    border:1px solid var(--red);
    padding:1px 5px;
    border-radius:var(--radius);
    margin-left:8px;
    white-space:nowrap;
    vertical-align:2px;
  }
  .pub-authors{
    font-size:13px;
    color:var(--ink-dim);
    margin:0 0 2px;
  }
  .pub-authors .self{color:var(--ink); font-weight:600;}
  .pub-venue{
    font-family:'IBM Plex Mono', monospace;
    font-size:12px;
    color:var(--ink-dim);
    margin:0;
  }
  .pub-venue a{color:var(--blue);}
  .pub-links{
    display:flex;
    gap:12px;
    margin:5px 0 0;
    font-family:'IBM Plex Mono', monospace;
    font-size:11.5px;
  }
  .pub-links a{color:var(--red);}
  .pub-links a:hover{color:var(--blue);}

  @media (max-width:560px){
    article.pub{grid-template-columns:1fr;}
    .pub-id{padding-top:0; margin-bottom:2px;}
    .masthead{flex-direction:column; align-items:flex-start;}
  }

  footer{
    border-top:3px solid var(--ink);
    padding:20px 0 40px;
    font-family:'IBM Plex Mono', monospace;
    font-size:12px;
    color:var(--ink-dim);
  }
  footer a{color:var(--ink-dim); border-bottom:1px solid var(--line);}
  footer a:hover{color:var(--red); border-color:var(--red);}
  .pub-links a.cites{color:var(--ink-dim);}
"""

def h_index(c):
    c = sorted((x or 0 for x in c), reverse=True)
    return sum(1 for i, x in enumerate(c, 1) if x >= i)

def render(papers, css):
    e = html.escape
    def authors(lst):
        return ", ".join(f'<span class="self">{e(a)}</span>' if SELF_RE.search(a) else e(a) for a in lst)
    rows, year = [], None
    for p in papers:
        if p["year"] != year:
            year = p["year"]
            rows.append(f'    <p class="year-row">{year}</p>\n')
        aid = p["arxiv"]
        abs_url = f"https://arxiv.org/abs/{aid}" if aid else f"{INSPIRE}/literature/{p['recid']}"
        ident = aid or f"INSPIRE {p['recid']}"
        tag = f' <span class="tag">{e(p["tag"])}</span>' if p["tag"] else ""
        links = [f'<a href="{abs_url}" target="_blank" rel="noopener">abs</a>']
        if aid:
            links.append(f'<a href="https://arxiv.org/pdf/{aid}" target="_blank" rel="noopener">pdf</a>')
        if p["doi"]:
            links.append(f'<a href="https://doi.org/{e(p["doi"])}" target="_blank" rel="noopener">doi</a>')
        if p["recid"] and p["cites"]:
            q = urllib.parse.quote(f"refersto:recid:{p['recid']}")
            links.append(f'<a class="cites" href="{INSPIRE}/literature?q={q}" target="_blank" '
                         f'rel="noopener">cited by {p["cites"]}</a>')
        link_block = "\n          ".join(links)
        rows.append(f'''
    <article class="pub">
      <div class="pub-id"><a href="{abs_url}" target="_blank" rel="noopener">{e(ident)}</a></div>
      <div class="pub-main">
        <p class="pub-title">{e(p["title"])}{tag}</p>
        <p class="pub-authors">{authors(p["authors"])}</p>
        <p class="pub-venue">{e(p["venue"] or "")}</p>
        <p class="pub-links">
          {link_block}
        </p>
      </div>
    </article>
''')
    years = [p["year"] for p in papers if p["year"]]
    cites = [p["cites"] for p in papers if p["cites"] is not None]
    unpub = sum(1 for p in papers if p["tag"] == "not yet published")
    cite_spans = (f'\n    <span><b>{sum(cites)}</b> citations</span>'
                  f'\n    <span><b>{h_index(cites)}</b> h-index</span>') if cites else ""
    today = datetime.date.today().isoformat()
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(DISPLAY_NAME)} — Publications</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,400;8..60,600;8..60,700&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
{css}
</style>
</head>
<body>

<div class="wrap">
  <header>
    <div class="masthead">
      <div>
        <h1 class="name">{e(DISPLAY_NAME)}</h1>
        <p class="affil">{e(AFFILIATION)}</p>
      </div>
      <div class="id-links">
        <a href="{INSPIRE}/authors/{INSPIRE_AUTHOR_RECID}" target="_blank" rel="noopener">INSPIRE-HEP ↗</a>
        <a href="{ARXIV_LIST_URL}" target="_blank" rel="noopener">arXiv ↗</a>
      </div>
    </div>
    <p class="research-line"><strong>Research:</strong>  {e(RESEARCH)}</p>
  </header>

  <div class="summary-bar">
    <span><b>{len(papers)}</b> papers</span>
    <span><b>{min(years)}–{max(years)}</b> range</span>
    <span><b>{unpub}</b> not yet published</span>{cite_spans}
  </div>

  <div class="listing">

{"".join(rows)}
  </div>

  <footer>
    {e(FOOTER_ADDRESS)} ·
    Full record on <a href="{INSPIRE}/authors/{INSPIRE_AUTHOR_RECID}" target="_blank" rel="noopener">INSPIRE-HEP</a> ·
    updated {today} from INSPIRE-HEP and arXiv
  </footer>
</div>

</body>
</html>
'''

# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--out", default=os.path.join(here, "martins-filho-publications.html"))
    ap.add_argument("--overrides", default=os.path.join(here, "overrides.json"))
    ap.add_argument("--style", default=os.path.join(here, "page_style.css"),
                    help="CSS file; if missing, the <style> of the existing page is reused")
    ap.add_argument("--group-by", choices=["arxiv", "publication"], default="arxiv",
                    help="year headings: year of the arXiv submission (default) or of publication")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="write even if the new list is much shorter than the current page")
    ap.add_argument("--offline", help=argparse.SUPPRESS)          # folder with saved API responses
    a = ap.parse_args()

    overrides = json.load(open(a.overrides, encoding="utf-8")) if os.path.exists(a.overrides) else {}
    print("INSPIRE ...", file=sys.stderr)
    hits = inspire_records(INSPIRE_AUTHOR_RECID, a.offline)
    ids = [h["metadata"]["arxiv_eprints"][0]["value"] for h in hits if h["metadata"].get("arxiv_eprints")]
    print(f"  {len(hits)} records; arXiv ...", file=sys.stderr)
    arx = arxiv_entries(ids, a.offline)
    papers = merge(hits, arx, overrides, a.group_by)
    if not papers:
        sys.exit("no papers found: page left unchanged")

    old = open(a.out, encoding="utf-8").read() if os.path.exists(a.out) else ""
    old_ids = set(re.findall(r'class="pub-id"><a [^>]*>([^<]+)</a>', old))
    new_ids = [p["arxiv"] or f"INSPIRE {p['recid']}" for p in papers]
    for i in new_ids:
        if old and i not in old_ids:
            print(f"  + new: {i}", file=sys.stderr)
    for i in sorted(old_ids - set(new_ids)):
        print(f"  - gone: {i}", file=sys.stderr)

    if old_ids and len(papers) < 0.8 * len(old_ids) and not a.force:
        sys.exit(f"only {len(papers)} papers found against {len(old_ids)} on the current page: "
                 "page left unchanged (use --force to write anyway)")

    m = re.search(r"<style>\n?(.*?)</style>", old, re.S)
    if os.path.exists(a.style):                        # 1) a CSS file, if you keep one
        css = open(a.style, encoding="utf-8").read().rstrip()
    elif m:                                            # 2) the style of the page being replaced
        css = m.group(1).rstrip()
    else:                                              # 3) the built-in style
        css = DEFAULT_CSS.strip("\n")
    if ".pub-links a.cites" not in css:
        css += "\n  .pub-links a.cites{color:var(--ink-dim);}"
    page = render(papers, css)
    strip_date = lambda t: re.sub(r"updated \d{4}-\d{2}-\d{2}", "", t)
    if old and strip_date(old) == strip_date(page):
        print("no changes: page left as it is", file=sys.stderr)
        return
    if a.dry_run:
        print(f"{len(papers)} papers (dry run, nothing written)", file=sys.stderr)
        return
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(a.out)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, a.out)
    print(f"wrote {a.out}: {len(papers)} papers", file=sys.stderr)

if __name__ == "__main__":
    main()
