"""Bibliographic data for a PDF: what the PDF itself says (DOI, arXiv id,
title), a lookup in public APIs that need no key, and output in Google
Scholar's style (its BibTeX layout and its APA citation line).

Sources, tried in this order (see lookup):
  - a DOI          -> Crossref (authoritative for anything with a DOI)
  - an arXiv id    -> arXiv (full author names), then Semantic Scholar to
                      find the published version of the preprint
  - a title only   -> Semantic Scholar, OpenAlex, Crossref, arXiv search
DBLP would be the best source for CS venues, but it now sits behind a
bot-protection challenge that API clients can't pass.

Everything here is best effort: a source that fails or rate-limits is
skipped, and lookup() returns None when nothing matches the title closely
enough — a wrong reference is worse than none.
"""

import difflib
import html
import logging
import math
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

logging.getLogger("pypdf").setLevel(logging.ERROR)  # font-encoding warnings on many PDFs, harmless here

USER_AGENT = "praxis.md bibliographic lookup (https://github.com/recod-ai/praxis.md)"
TIMEOUT = 15
MIN_TITLE_SIMILARITY = 0.85

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>,;]+)", re.I)
ARXIV_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(\d{4}\.\d{4,5})", re.I)


# --- what the PDF says ---------------------------------------------------

def extract_hints(path: Path) -> dict:
    """DOI, arXiv id and a title guess from the PDF's first page: the title
    is the largest text on it, skipping arXiv's sideways stamp, which is
    often larger still. Falls back to the PDF's own Title metadata, which is
    usually empty or wrong."""
    hints = {"doi": None, "arxiv": None, "title": None}
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if not reader.pages:
            return hints
        spans: list[tuple[float, str]] = []

        def visit(text, cm, tm, font, size):
            if text.strip():
                scale = math.hypot(tm[0], tm[1]) * math.hypot(cm[0], cm[1])
                spans.append((round((size or 0) * scale, 1), text))

        text = reader.pages[0].extract_text(visitor_text=visit) or ""
        meta_title = ((reader.metadata or {}).get("/Title") or "").strip()
    except Exception:
        return hints

    text = unicodedata.normalize("NFKC", text)
    arxiv = ARXIV_RE.search(text)
    if arxiv:
        hints["arxiv"] = arxiv.group(1)
    doi = DOI_RE.search(text)
    if doi:
        value = doi.group(1).rstrip(".)]")
        arxiv_doi = ARXIV_DOI_RE.match(value)
        if arxiv_doi:
            hints["arxiv"] = hints["arxiv"] or arxiv_doi.group(1)
        else:
            hints["doi"] = value

    spans = [(s, unicodedata.normalize("NFKC", t)) for s, t in spans if not ARXIV_RE.search(t)]
    if spans:
        biggest = max(s for s, _ in spans)
        guess = re.sub(r"\s+", " ", " ".join(t.strip() for s, t in spans if s >= biggest - 0.5)).strip()
        if 10 <= len(guess) <= 300:
            hints["title"] = guess
    if not hints["title"] and 10 <= len(meta_title) <= 300 and not meta_title.lower().endswith((".pdf", ".dvi", ".tex")):
        hints["title"] = meta_title
    return hints


# --- normalized record -----------------------------------------------------
# {"type": "inproceedings" | "article" | "preprint",
#  "title", "authors": [{"given", "family"}], "venue", "volume", "number",
#  "pages", "year", "publisher", "doi", "arxiv", "source"}

def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", title or "").lower()).strip()


def title_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm_title(a), _norm_title(b)).ratio()


def _split_name(name: str) -> dict:
    name = re.sub(r"\s+\d{4}$", "", (name or "").strip())  # DBLP-style disambiguation suffix
    if "," in name:
        family, given = [p.strip() for p in name.split(",", 1)]
        return {"given": given, "family": family}
    parts = name.split()
    if len(parts) == 1:
        return {"given": "", "family": parts[0]}
    # "Ludwig van Beethoven" -> family "van Beethoven"
    cut = len(parts) - 1
    while cut > 1 and parts[cut - 1][:1].islower():
        cut -= 1
    return {"given": " ".join(parts[:cut]), "family": " ".join(parts[cut:])}


def _clean_text(value: str | None) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", "", value or ""))
    return re.sub(r"\s+", " ", value).strip()


def _get(client: httpx.Client, url: str, **params) -> httpx.Response | None:
    """One GET, retried twice (after 2 s, then 4 s) when the API says it's
    busy — Semantic Scholar's keyless pool is shared and often is."""
    for attempt in range(3):
        try:
            res = client.get(url, params=params or None)
        except httpx.HTTPError:
            return None
        if res.status_code == 429 and attempt < 2:
            time.sleep(2 * (attempt + 1))
            continue
        return res if res.status_code == 200 else None
    return None


# --- sources -------------------------------------------------------------

CROSSREF_TYPES = {"journal-article": "article", "proceedings-article": "inproceedings", "posted-content": "preprint"}


def _from_crossref(msg: dict) -> dict:
    issued = (msg.get("issued") or msg.get("published") or {}).get("date-parts") or [[None]]
    return {
        "type": CROSSREF_TYPES.get(msg.get("type"), "article"),
        "title": _clean_text((msg.get("title") or [""])[0]),
        "authors": [{"given": a.get("given", ""), "family": a.get("family", "")} for a in msg.get("author") or [] if a.get("family")],
        "venue": _clean_text((msg.get("container-title") or [""])[0]),
        "volume": msg.get("volume"),
        "number": msg.get("issue"),
        "pages": msg.get("page"),
        "year": issued[0][0],
        "publisher": msg.get("publisher"),
        "doi": msg.get("DOI"),
        "source": "Crossref",
    }


def crossref_by_doi(client: httpx.Client, doi: str) -> dict | None:
    res = _get(client, f"https://api.crossref.org/works/{doi}")
    return _from_crossref(res.json()["message"]) if res else None


def crossref_by_title(client: httpx.Client, title: str) -> dict | None:
    res = _get(client, "https://api.crossref.org/works", **{"query.bibliographic": title, "rows": 5})
    if not res:
        return None
    for item in res.json()["message"].get("items", []):
        record = _from_crossref(item)
        if title_similarity(record["title"], title) >= MIN_TITLE_SIMILARITY:
            return record
    return None


ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _from_arxiv_entry(entry: ET.Element) -> dict:
    arxiv_id = re.sub(r"v\d+$", "", (entry.findtext("a:id", "", ATOM) or "").rsplit("/abs/", 1)[-1])
    return {
        "type": "preprint",
        "title": _clean_text(entry.findtext("a:title", "", ATOM)),
        "authors": [_split_name(a.findtext("a:name", "", ATOM)) for a in entry.findall("a:author", ATOM)],
        "year": int((entry.findtext("a:published", "", ATOM) or "0")[:4]) or None,
        "arxiv": arxiv_id,
        "doi": entry.findtext("arxiv:doi", None, ATOM),
        "source": "arXiv",
    }


def arxiv_by_id(client: httpx.Client, arxiv_id: str) -> dict | None:
    res = _get(client, "https://export.arxiv.org/api/query", id_list=arxiv_id)
    if not res:
        return None
    entry = ET.fromstring(res.text).find("a:entry", ATOM)
    if entry is None or entry.find("a:title", ATOM) is None:
        return None
    return _from_arxiv_entry(entry)


def arxiv_by_title(client: httpx.Client, title: str) -> dict | None:
    words = re.sub(r"[^\w\s]", " ", title).split()
    res = _get(client, "https://export.arxiv.org/api/query", search_query="ti:" + " AND ti:".join(words[:12]), max_results=5)
    if not res:
        return None
    for entry in ET.fromstring(res.text).findall("a:entry", ATOM):
        record = _from_arxiv_entry(entry)
        if title_similarity(record["title"], title) >= MIN_TITLE_SIMILARITY:
            return record
    return None


S2_FIELDS = "title,year,venue,publicationVenue,journal,authors,externalIds,publicationTypes"


def _from_s2(paper: dict) -> dict:
    venue = paper.get("publicationVenue") or {}
    journal = paper.get("journal") or {}
    kind = "inproceedings" if venue.get("type") == "conference" or "Conference" in (paper.get("publicationTypes") or []) else "article"
    ids = paper.get("externalIds") or {}
    venue_name = venue.get("name") or paper.get("venue") or journal.get("name") or ""
    if venue_name.lower() in ("arxiv.org", "arxiv") or not venue_name:
        kind = "preprint"
    return {
        "type": kind,
        "title": _clean_text(paper.get("title")),
        "authors": [_split_name(a.get("name", "")) for a in paper.get("authors") or []],
        "venue": venue_name,
        "volume": (journal.get("volume") or "").strip() or None,
        "pages": (journal.get("pages") or "").strip() or None,
        "year": paper.get("year"),
        "doi": ids.get("DOI"),
        "arxiv": ids.get("ArXiv"),
        "source": "Semantic Scholar",
    }


def s2_by_arxiv(client: httpx.Client, arxiv_id: str) -> dict | None:
    res = _get(client, f"https://api.semanticscholar.org/graph/v1/paper/ARXIV:{arxiv_id}", fields=S2_FIELDS)
    return _from_s2(res.json()) if res else None


def s2_by_title(client: httpx.Client, title: str) -> dict | None:
    res = _get(client, "https://api.semanticscholar.org/graph/v1/paper/search/match", query=title, fields=S2_FIELDS)
    if not res:
        return None
    for paper in res.json().get("data", []):
        record = _from_s2(paper)
        if title_similarity(record["title"], title) >= MIN_TITLE_SIMILARITY:
            return record
    return None


def openalex_by_title(client: httpx.Client, title: str) -> dict | None:
    res = _get(client, "https://api.openalex.org/works", filter=f"title.search:{re.sub(r'[,:|]', ' ', title)}", **{"per-page": 5})
    if not res:
        return None
    for work in res.json().get("results", []):
        if title_similarity(work.get("title") or "", title) < MIN_TITLE_SIMILARITY:
            continue
        # the first place it was published, if any — arXiv and repositories
        # are only the fallback
        sources = [(loc or {}).get("source") or {} for loc in [work.get("primary_location")] + (work.get("locations") or [])]
        published = next((src for src in sources if src.get("type") in ("journal", "conference")
                          and "arxiv" not in (src.get("display_name") or "").lower()), None)
        on_arxiv = any("arxiv" in (src.get("display_name") or "").lower() for src in sources)
        biblio = work.get("biblio") or {}
        pages = "-".join(p for p in (biblio.get("first_page"), biblio.get("last_page")) if p) or None
        doi = (work.get("doi") or "").removeprefix("https://doi.org/") or None
        if published:
            kind, venue = {"conference": "inproceedings"}.get(published["type"], "article"), published.get("display_name") or ""
        else:
            kind, venue = ("preprint" if on_arxiv else "article"), ""
        arxiv = re.search(r"arxiv\.(\d{4}\.\d{4,5})", doi or "", re.I)
        return {
            "type": kind,
            "title": _clean_text(work.get("title")),
            "authors": [_split_name((a.get("author") or {}).get("display_name", "")) for a in work.get("authorships") or []],
            "venue": venue,
            "volume": biblio.get("volume"),
            "number": biblio.get("issue"),
            "pages": pages,
            "year": work.get("publication_year"),
            "doi": None if arxiv else doi,
            "arxiv": arxiv.group(1) if arxiv else None,
            "source": "OpenAlex",
        }
    return None


INITIALS_RE = re.compile(r"^(?:[A-Z]\.?[\s-]*)+$")


def _with_full_names(client: httpx.Client, record: dict) -> dict:
    """Semantic Scholar sometimes abbreviates given names ("A. Krizhevsky");
    OpenAlex usually has them in full — taken only when the author lists
    line up."""
    authors = record.get("authors") or []
    if not any(INITIALS_RE.match(a.get("given") or "") for a in authors):
        return record
    other = openalex_by_title(client, record["title"])
    if not other or len(other["authors"]) != len(authors):
        return record
    if any(_ascii(a["family"]).lower() != _ascii(b["family"]).lower() for a, b in zip(authors, other["authors"])):
        return record
    return {**record, "authors": other["authors"]}


def _complete(record: dict | None) -> bool:
    """Good enough to stop looking: a preprint, or something with a venue."""
    return bool(record) and (record["type"] == "preprint" or bool(record.get("venue")))


def _published_version(client: httpx.Client, preprint: dict, s2: dict | None) -> dict:
    """A preprint whose published version is known: venue and pages from
    the published record (Crossref when it has a DOI), full author names
    from arXiv — Semantic Scholar often abbreviates them."""
    if not s2 or s2["type"] == "preprint":
        return preprint
    published = None
    if s2.get("doi") and not ARXIV_DOI_RE.match(s2["doi"]):
        published = crossref_by_doi(client, s2["doi"])
    published = published or s2
    if title_similarity(published["title"], preprint["title"]) < MIN_TITLE_SIMILARITY:
        return preprint
    return {**published, "authors": preprint["authors"] or published["authors"], "arxiv": preprint["arxiv"]}


def lookup(hints: dict, query: str | None = None) -> dict | None:
    """The best record for a PDF. `query`, when given (typed by the user),
    replaces what the PDF said: a DOI, an arXiv id, or a title."""
    doi, arxiv_id, title = hints.get("doi"), hints.get("arxiv"), hints.get("title")
    if query and query.strip():
        q = query.strip()
        doi = arxiv_id = title = None
        if m := re.search(r"(10\.\d{4,9}/\S+)", q):
            doi = m.group(1)
            if a := ARXIV_DOI_RE.match(doi):
                doi, arxiv_id = None, a.group(1)
        elif m := re.fullmatch(r"(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?", q, re.I):
            arxiv_id = m.group(1)
        else:
            title = q

    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True) as client:
        if doi:
            record = crossref_by_doi(client, doi)
            if record:
                return record
        if arxiv_id:
            preprint = arxiv_by_id(client, arxiv_id)
            if preprint:
                published = s2_by_arxiv(client, arxiv_id)
                if not _complete(published) or published["type"] == "preprint":
                    published = openalex_by_title(client, preprint["title"])
                return _published_version(client, preprint, published)
        if title:
            found = None
            for source in (s2_by_title, openalex_by_title, crossref_by_title):
                candidate = source(client, title)
                if _complete(candidate):
                    found = candidate
                    break
                found = found or candidate
            if found and found["source"] == "Semantic Scholar":
                found = _with_full_names(client, found)
            if found and found.get("arxiv") and found["type"] == "preprint":
                return arxiv_by_id(client, found["arxiv"]) or found
            if found:
                if found.get("arxiv"):
                    preprint = arxiv_by_id(client, found["arxiv"])
                    if preprint:
                        return _published_version(client, preprint, found)
                if found.get("doi") and found["source"] != "Crossref" and not ARXIV_DOI_RE.match(found["doi"]):
                    return crossref_by_doi(client, found["doi"]) or found
                return found
            return arxiv_by_title(client, title)
    return None


# --- Google Scholar's style ------------------------------------------------

# Scholar's names for the venues people here cite most; anything else is
# just put in sentence case.
SCHOLAR_VENUES = {
    "neural information processing systems": "Advances in neural information processing systems",
    "advances in neural information processing systems": "Advances in neural information processing systems",
    "computer vision and pattern recognition": "Proceedings of the IEEE/CVF conference on computer vision and pattern recognition",
    "ieee/cvf conference on computer vision and pattern recognition": "Proceedings of the IEEE/CVF conference on computer vision and pattern recognition",
    "ieee conference on computer vision and pattern recognition": "Proceedings of the IEEE conference on computer vision and pattern recognition",
    "international conference on computer vision": "Proceedings of the IEEE/CVF international conference on computer vision",
    "european conference on computer vision": "European conference on computer vision",
    "international conference on machine learning": "International conference on machine learning",
    "international conference on learning representations": "International conference on learning representations",
    "aaai conference on artificial intelligence": "Proceedings of the AAAI conference on artificial intelligence",
    "knowledge discovery and data mining": "Proceedings of the ACM SIGKDD international conference on knowledge discovery & data mining",
    "annual meeting of the association for computational linguistics": "Proceedings of the annual meeting of the association for computational linguistics",
    "conference on empirical methods in natural language processing": "Proceedings of the conference on empirical methods in natural language processing",
    "north american chapter of the association for computational linguistics": "Proceedings of the conference of the North American chapter of the association for computational linguistics",
    "international joint conference on artificial intelligence": "Proceedings of the international joint conference on artificial intelligence",
    "conference on fairness, accountability and transparency": "Proceedings of the ACM conference on fairness, accountability, and transparency",
    "journal of machine learning research": "Journal of machine learning research",
    "j. mach. learn. res.": "Journal of machine learning research",
    "transactions on machine learning research": "Transactions on machine learning research",
}

SMALL_WORDS = {"a", "an", "the", "on", "of", "in", "at", "to", "for", "and", "or", "from", "by", "with", "as", "is", "are", "via"}


def _keep_case(word: str) -> bool:
    """An acronym or a name with inner capitals (BERT, ImageNet, GANs, 3D)."""
    letters = re.sub(r"[^A-Za-z]", "", word)
    return len(letters) >= 2 and any(c.isupper() for c in letters[1:])


def sentence_case(text: str) -> str:
    """Scholar writes titles and venues in sentence case. Unlike Scholar,
    acronyms and names with inner capitals are kept (BERT, not Bert)."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return text
    letters = [c for c in text if c.isalpha()]
    shouting = letters and sum(c.isupper() for c in letters) / len(letters) > 0.6
    words = []
    for word in text.split(" "):
        parts = re.split(r"(-|/)", word)
        words.append("".join(p if (not shouting and _keep_case(p)) else p.lower() for p in parts))
    first = words[0]
    words[0] = first[:1].upper() + first[1:]
    return " ".join(words)


def _plain_venue(venue: str) -> str:
    """A venue name without the edition details publishers add: the year,
    the ordinal, the acronym in parentheses — "2016 IEEE Conference on
    Computer Vision and Pattern Recognition (CVPR)" -> "IEEE Conference on
    Computer Vision and Pattern Recognition"."""
    venue = re.sub(r"^\s*(?:\d{4}\s+|\d+(?:st|nd|rd|th)\s+)+", "", venue)
    venue = re.sub(r"\s*\([A-Za-z0-9/&' -]+\)\s*$", "", venue)
    venue = re.sub(r",?\s*\d{4}\s*$", "", venue)
    return venue.strip(" ,")


def scholar_venue(record: dict) -> str:
    venue = _clean_text(record.get("venue"))
    if not venue:
        return ""
    plain = _plain_venue(venue)
    without_proceedings = re.sub(r"^proceedings of the\s+(?:\d+(?:st|nd|rd|th)\s+)?", "", plain, flags=re.I)
    known = SCHOLAR_VENUES.get(plain.lower()) or SCHOLAR_VENUES.get(without_proceedings.lower())
    return known or sentence_case(plain)


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def scholar_key(record: dict) -> str:
    """Scholar's key: first author's family name, year, first word of the
    title that isn't a small word — vaswani2017attention."""
    family = record["authors"][0]["family"] if record.get("authors") else "anon"
    family = re.sub(r"[^a-z]", "", _ascii(family.split()[-1]).lower()) or "anon"
    words = [re.sub(r"[^a-z0-9]", "", _ascii(w).lower()) for w in (record.get("title") or "").split()]
    word = next((w for w in words if w and w not in SMALL_WORDS), "")
    return f"{family}{record.get('year') or ''}{word}"


def _neurips_volume(record: dict) -> str | None:
    if record.get("volume") or scholar_venue(record) != "Advances in neural information processing systems":
        return record.get("volume")
    year = record.get("year")
    return str(year - 1987) if isinstance(year, int) and year > 1987 else None


def _pages(pages) -> str | None:
    pages = str(pages or "").strip()
    return re.sub(r"\s*[-–—]+\s*", "--", pages) if pages else None


def format_bibtex(record: dict, exact: bool = False) -> str:
    """BibTeX laid out the way Scholar exports it: its key, its field order,
    `field={value}`, two-space indent, authors as "Family, Given and …".
    `exact` keeps what someone typed in the reference's fields — no sentence
    case, no Scholar venue names, and the DOI kept rather than dropped."""
    authors = " and ".join(
        f"{a['family']}, {a['given']}".strip(", ") for a in record.get("authors") or [] if a.get("family")
    )
    title = _clean_text(record.get("title")) if exact else sentence_case(record.get("title", ""))
    venue = _clean_text(record.get("venue")) if exact else scholar_venue(record)
    fields: list[tuple[str, str | None]] = [("title", title), ("author", authors)]
    kind = record.get("type")
    if kind == "preprint":
        entry = "article"
        arxiv = f"arXiv preprint arXiv:{record['arxiv']}" if record.get("arxiv") else None
        fields.append(("journal", (venue or arxiv) if exact else arxiv))
    elif kind == "inproceedings":
        entry = "inproceedings"
        volume = record.get("volume") if exact else _neurips_volume(record)
        fields += [("booktitle", venue), ("volume", volume)]
        if exact:
            fields.append(("number", record.get("number")))
        fields.append(("pages", _pages(record.get("pages"))))
    else:
        entry = "article"
        fields += [
            ("journal", venue),
            ("volume", record.get("volume")),
            ("number", record.get("number")),
            ("pages", _pages(record.get("pages"))),
        ]
    fields.append(("year", str(record["year"]) if record.get("year") else None))
    if kind != "preprint" or exact:
        fields.append(("publisher", record.get("publisher")))
    if exact:
        fields.append(("doi", record.get("doi")))
    body = ",\n".join(f"  {name}={{{_squash(value)}}}" for name, value in fields if value)
    return f"@{entry}{{{scholar_key(record)},\n{body}\n}}"


def _squash(value) -> str:
    """Collapse runs of whitespace to one space (kept out of the f-string above:
    a backslash inside an f-string expression is a SyntaxError before 3.12)."""
    return re.sub(r"\s+", " ", str(value)).strip()


def _initials(given: str) -> str:
    parts = [p for p in re.split(r"[\s.]+", given or "") if p]
    return " ".join("-".join(f"{s[0]}." for s in p.split("-") if s) for p in parts)


def citation(record: dict, exact: bool = False) -> dict:
    """Scholar's APA line, split so the venue can be set in italics:
    {"before", "venue", "after"}. `exact` writes the title and venue as the
    record has them (a stored BibTeX is already in Scholar's style, or was
    typed that way on purpose)."""
    names = [f"{a['family']}, {_initials(a['given'])}".strip(", ") for a in record.get("authors") or [] if a.get("family")]
    if len(names) > 7:
        authors = ", ".join(names[:6]) + ", ... & " + names[-1]
    elif len(names) > 1:
        authors = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        authors = names[0] if names else ""
    title = (_clean_text(record.get("title")) if exact else sentence_case(record.get("title", ""))).rstrip(".")
    year = f"({record['year']})" if record.get("year") else "(n.d.)"
    before = f"{authors} {year}. {title}. ".lstrip()
    kind = record.get("type")
    pages = (_pages(record.get("pages")) or "").replace("--", "-")
    if kind == "preprint":
        venue = f"arXiv preprint arXiv:{record['arxiv']}" if record.get("arxiv") else (exact and _clean_text(record.get("venue"))) or "Preprint"
        return {"before": before, "venue": venue, "after": "."}
    venue = _clean_text(record.get("venue")) if exact else scholar_venue(record)
    if kind == "inproceedings":
        return {"before": before + "In ", "venue": venue, "after": f" (pp. {pages})." if pages else "."}
    after = ""
    if record.get("volume"):
        after += f", {record['volume']}"
        if record.get("number"):
            after += f"({record['number']})"
    if pages:
        after += f", {pages}"
    return {"before": before, "venue": venue, "after": after + "."}


# --- reading BibTeX back (manual edits) -----------------------------------

def parse_bibtex(text: str) -> dict | None:
    """The first entry of a BibTeX string, as a record — enough to show the
    summary and citation for an entry someone edited by hand."""
    m = re.search(r"@(\w+)\s*\{\s*([^,\s]*)\s*,", text or "")
    if not m:
        return None
    entry_type = m.group(1).lower()
    fields: dict[str, str] = {}
    i = m.end()
    while i < len(text):
        fm = re.compile(r"\s*([A-Za-z][\w-]*)\s*=\s*").match(text, i)
        if not fm:
            break
        name, i = fm.group(1).lower(), fm.end()
        if i < len(text) and text[i] == "{":
            depth, j = 0, i
            while j < len(text):
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                if depth == 0:
                    break
                j += 1
            value, i = text[i + 1:j], j + 1
        elif i < len(text) and text[i] == '"':
            j = text.index('"', i + 1) if '"' in text[i + 1:] else len(text)
            value, i = text[i + 1:j], j + 1
        else:
            vm = re.compile(r"[^,}\s]+").match(text, i)
            value, i = (vm.group(0), vm.end()) if vm else ("", i)
        fields[name] = re.sub(r"\s+", " ", value.replace("{", "").replace("}", "")).strip()
        cm = re.compile(r"\s*,").match(text, i)
        if not cm:
            break
        i = cm.end()
    if not fields.get("title"):
        return None
    venue = fields.get("booktitle") or fields.get("journal") or ""
    arxiv = re.search(r"arXiv:(\d{4}\.\d{4,5})", venue)
    kind = "preprint" if arxiv else ("inproceedings" if entry_type in ("inproceedings", "conference") else "article")
    year = fields.get("year", "")
    return {
        "type": kind,
        "title": fields["title"],
        "authors": [_split_name(a) for a in re.split(r"\s+and\s+", fields.get("author", "")) if a.strip()],
        "venue": venue if not arxiv else "",
        "volume": fields.get("volume"),
        "number": fields.get("number"),
        "pages": fields.get("pages"),
        "year": int(year) if year.isdigit() else (year or None),
        "publisher": fields.get("publisher"),
        "doi": fields.get("doi"),
        "arxiv": arxiv.group(1) if arxiv else None,
        "key": m.group(2),
        "source": "manual",
    }
