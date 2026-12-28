"""Extreme Brain's deterministic, rolling news desk. Python standard library only."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import escape, unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, urljoin
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo
import summarize

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "news" / "state.json"
SITE = ROOT / "_site"
SNAPSHOT = ROOT / "news" / "published.json"
UTC = timezone.utc
CENTRAL = ZoneInfo("America/Chicago")
WINDOW = timedelta(hours=24)
MAX_BYTES = 3_000_000
PUBLIC_FEEDS = (
    ("Ars Technica", "https://arstechnica.com/ai/feed/"),
    ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("WIRED", "https://www.wired.com/feed/tag/ai/latest/rss"),
    ("MIT Technology Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
    ("MIT News", "https://news.mit.edu/rss/topic/artificial-intelligence2"),
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Anthropic Newsroom", "https://www.anthropic.com/news"),
    ("CIO", "https://www.cio.com/feed/"),
    ("Computerworld", "https://www.computerworld.com/index.rss"),
    ("InformationWeek", "https://www.informationweek.com/rss.xml"),
)
ENTERPRISE_FEEDS = {"CIO", "Computerworld", "InformationWeek"}
# Deliberate allowlist for Google Alerts. Direct feeds are also validated against these domains.
TRUSTED = {
    "arstechnica.com": "Ars Technica", "theverge.com": "The Verge",
    "techcrunch.com": "TechCrunch", "wired.com": "WIRED",
    "technologyreview.com": "MIT Technology Review", "mit.edu": "MIT News",
    "openai.com": "OpenAI", "deepmind.google": "Google DeepMind",
    "anthropic.com": "Anthropic", "blog.google": "Google", "reuters.com": "Reuters",
    "apnews.com": "Associated Press", "bbc.com": "BBC", "bbc.co.uk": "BBC",
    "ft.com": "Financial Times", "wsj.com": "The Wall Street Journal",
    "bloomberg.com": "Bloomberg", "nytimes.com": "The New York Times",
    "cnbc.com": "CNBC", "theguardian.com": "The Guardian", "spectrum.ieee.org": "IEEE Spectrum",
    "theregister.com": "The Register", "bleepingcomputer.com": "BleepingComputer",
    "nist.gov": "NIST", "cisa.gov": "CISA", "microsoft.com": "Microsoft",
    "nvidia.com": "NVIDIA", "meta.com": "Meta", "huggingface.co": "Hugging Face",
    "nature.com": "Nature", "science.org": "Science", "arxiv.org": "arXiv",
    "venturebeat.com": "VentureBeat", "businessinsider.com": "Business Insider",
    "cio.com": "CIO", "computerworld.com": "Computerworld",
    "informationweek.com": "InformationWeek", "infoworld.com": "InfoWorld",
    "networkworld.com": "Network World", "csoonline.com": "CSO",
    "axios.com": "Axios", "semianalysis.com": "SemiAnalysis", "tomshardware.com": "Tom's Hardware",
}
# Publisher homepages are explicit, trusted HTTPS destinations, not arbitrary article origins.
SOURCE_HOME = {
    "Ars Technica": "https://arstechnica.com/", "The Verge": "https://www.theverge.com/",
    "TechCrunch": "https://techcrunch.com/", "WIRED": "https://www.wired.com/",
    "MIT Technology Review": "https://www.technologyreview.com/", "MIT News": "https://news.mit.edu/",
    "OpenAI": "https://openai.com/", "Google DeepMind": "https://deepmind.google/",
    "Anthropic": "https://www.anthropic.com/", "Google": "https://blog.google/",
    "Reuters": "https://www.reuters.com/", "Associated Press": "https://apnews.com/",
    "BBC": "https://www.bbc.com/", "Financial Times": "https://www.ft.com/",
    "The Wall Street Journal": "https://www.wsj.com/", "Bloomberg": "https://www.bloomberg.com/",
    "The New York Times": "https://www.nytimes.com/", "CNBC": "https://www.cnbc.com/",
    "The Guardian": "https://www.theguardian.com/", "IEEE Spectrum": "https://spectrum.ieee.org/",
    "The Register": "https://www.theregister.com/", "BleepingComputer": "https://www.bleepingcomputer.com/",
    "NIST": "https://www.nist.gov/", "CISA": "https://www.cisa.gov/",
    "Microsoft": "https://www.microsoft.com/", "NVIDIA": "https://www.nvidia.com/",
    "Meta": "https://www.meta.com/", "Hugging Face": "https://huggingface.co/",
    "Nature": "https://www.nature.com/", "Science": "https://www.science.org/",
    "arXiv": "https://arxiv.org/", "VentureBeat": "https://venturebeat.com/",
    "Business Insider": "https://www.businessinsider.com/", "CIO": "https://www.cio.com/",
    "Computerworld": "https://www.computerworld.com/", "InformationWeek": "https://www.informationweek.com/",
    "InfoWorld": "https://www.infoworld.com/", "Network World": "https://www.networkworld.com/",
    "CSO": "https://www.csoonline.com/", "Axios": "https://www.axios.com/",
    "SemiAnalysis": "https://semianalysis.com/", "Tom's Hardware": "https://www.tomshardware.com/",
}

PRIMARY = {"OpenAI", "Google DeepMind", "Anthropic", "Google", "NIST", "CISA", "MIT News",
           "Microsoft", "NVIDIA", "Meta", "Hugging Face", "Nature", "Science", "arXiv"}
CATEGORIES = ("AI & Research", "Security & Policy", "Technology & Industry")
RISK = re.compile(r"\b(security|cyber|breach|hack|vulnerability|regulat\w*|policy|law|legislation|safety|alignment|rogue|risk|guardrails?|lawsuit|privacy|fraud|export controls?)\b", re.I)
INDUSTRY = re.compile(r"\b(chips?|semiconductors?|nvidia|intel|amd|data cent[er]+s?|infrastructure|investment|funding|acquisition|startup|enterprise|cloud|product|market|hardware|business|partnership)\b", re.I)
TOPIC = re.compile(r"\b(ai|artificial intelligence|agentic|chatgpt|openai|anthropic|claude|gemini|deepmind|machine learning|llm|large language models?|robots?|robotics|nvidia|semiconductors?|gpus?|data cent[er]+s?|cybersecurity|quantum|copilot|mistral)\b", re.I)
# A narrower AI filter prevents general enterprise-IT feeds from flooding the desk.
AI_TERMS = re.compile(r"\b(ai|artificial intelligence|agentic|rogue agents?|chatgpt|openai|anthropic|claude|gemini|deepmind|machine learning|llms?|large language models?|copilot|generative models?)\b", re.I)
BUSINESS_CONTEXT = re.compile(r"\b(enterprises?|corporat\w*|compan(?:y|ies)|business(?:es)?|workforces?|employees?|workplace|organizations?|firms?|employers?|operations?|customers?|CIOs?|CTOs?|CFOs?|CEOs?|banks?|insurers?|retailers?|manufactur\w*|airlines?|hospitals?|healthcare|refiner\w*|supply chains?|IT departments?|call cent(?:er|re)s?)\b", re.I)
ADOPTION_ACTION = re.compile(r"\b(adopt\w*|deploy\w*|implement\w*|integrat\w*|roll[ -]?out\w*|roll(?:s|ed|ing)? out|pilots?|pilot(?:ing|ed)|scale[sd]?|scaling|us(?:e[sd]?|ing)|automat\w*|operationaliz\w*|introduc\w*|embed\w*|invest\w*|moderniz\w*|productivity|cost savings|return on investment|ROI)\b", re.I)
URGENT = re.compile(r"\b(critical vulnerability|security incident|data breach|cyberattack|emergency|major outage|suspends?|halted|recall|ban|exploited)\b", re.I)
STOP = set("a an the is are was were be has have had with in of to and or for by on as at from after over new says said ai artificial intelligence".split())
STAMP_KEYS = ("published", "pubDate", "date", "updated")

class Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"): self.skip += 1
        if tag in ("p", "div", "br", "li"): self.parts.append(" ")
    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip: self.skip -= 1
        if tag in ("p", "div", "li"): self.parts.append(" ")
    def handle_data(self, text):
        if not self.skip: self.parts.append(text)

def clean(s):
    p = Cleaner()
    p.feed(s or "")
    return re.sub(r"\s+", " ", unescape(" ".join(p.parts))).strip()

def source_evidence(text, title, source):
    """Use bounded public feed/listing text transiently; never persist publisher prose."""
    text = clean(text)
    text = re.sub(r"^(?:Read more:|Read more|Continue reading)\s*", "", text, flags=re.I)
    if text.lower().startswith(title.lower()):
        text = text[len(title):].strip(" -–—:|")
    if not text or text.casefold() in {title.casefold(), source.casefold()}:
        return ""
    return " ".join(text.split()[:300])[:2400]

def local(tag):
    return tag.split("}")[-1]

def field(node, *names):
    for name in names:
        for child in node:
            if local(child.tag) == name:
                return "".join(child.itertext()).strip()
    return ""

def timestamp(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try: dt = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError): return None
    if dt.tzinfo is None:
        # A date without a timezone is not reliable enough to enforce the 24-hour window.
        return None
    return dt.astimezone(UTC)

def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

def canonical(raw):
    try:
        p = urlsplit(unescape(raw).strip())
        if p.hostname in {"www.google.com", "google.com"} and p.path == "/url":
            raw = dict(parse_qsl(p.query)).get("url") or dict(parse_qsl(p.query)).get("q")
            if not raw: return None
            p = urlsplit(raw)
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            return None
        host = p.hostname.lower()
        # No Google redirect links, internal addresses or unapproved domains reach the site.
        if not any(host == d or host.endswith("." + d) for d in TRUSTED):
            return None
        params = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                  if not k.lower().startswith("utm_") and k.lower() not in
                  {"fbclid", "gclid", "mc_cid", "mc_eid", "ocid", "ref", "ref_src", "srsltid"}]
        return urlunsplit(("https", host, p.path or "/", urlencode(params), ""))
    except (TypeError, ValueError):
        return None

def publisher(url):
    host = urlsplit(url).hostname or ""
    for domain in sorted(TRUSTED, key=len, reverse=True):
        if host == domain or host.endswith("." + domain):
            return TRUSTED[domain]
    return None

def link(node):
    links = [c for c in node if local(c.tag) == "link"]
    for c in links:
        if c.attrib.get("rel", "alternate") == "alternate":
            value = c.attrib.get("href") or (c.text or "")
            if value: return value
    return field(node, "guid")

def enterprise_adoption(title, context=""):
    """Editorial signal, not proof of a company's deployment or results."""
    text = title + " " + context
    return bool(AI_TERMS.search(text) and BUSINESS_CONTEXT.search(text) and ADOPTION_ACTION.search(text))

def is_enterprise(item):
    return bool(item.get("enterprise_adoption", False) or enterprise_adoption(item["title"], item.get("excerpt", "")))

def category(title, excerpt, adoption=False):
    text = title + " " + excerpt
    if RISK.search(text): return CATEGORIES[1]
    if adoption or enterprise_adoption(title, excerpt) or INDUSTRY.search(text): return CATEGORIES[2]
    return CATEGORIES[0]

def parse_feed(raw, name, now):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsafe feed XML")
    root = ET.fromstring(raw)
    if local(root.tag).lower() not in {"rss", "feed", "rdf"}:
        raise ValueError("Not an RSS or Atom feed")
    entries = [e for e in root.iter() if local(e.tag) in {"item", "entry"}]
    items = []
    date_count = 0
    for entry in entries:
        dt = timestamp(field(entry, *STAMP_KEYS))
        if not dt: continue
        date_count += 1
        if not (now - WINDOW < dt <= now + timedelta(minutes=10)): continue
        url = canonical(link(entry))
        if not url: continue
        source = publisher(url)
        title = clean(field(entry, "title"))
        if not title or len(title) > 300: continue
        summary = field(entry, "summary", "description", "content")
        # Some publishers provide a longer text field in RSS or Atom. Use it only
        # transiently, as evidence; never fetch a paywalled article or store the feed body.
        available = [source_evidence(field(entry, name), title, source)
                     for name in ("summary", "description", "content", "encoded")]
        evidence = max(available, key=len, default="")
        # Use a bounded portion of the publisher's feed metadata for classification.
        context = " ".join(clean(summary).split()[:70])
        combined = title + " " + context
        if name == "Google Alerts" and not (TOPIC.search(combined) or AI_TERMS.search(combined)):
            continue
        if name in ENTERPRISE_FEEDS and not AI_TERMS.search(combined):
            continue
        adoption = enterprise_adoption(title, context)
        items.append({
            "id": sha256(url.encode()).hexdigest()[:20], "url": url,
            "title": title, "source": source, "_evidence": evidence,
            "sources": [source], "published_at": iso(dt), "category": category(title, context, adoption),
            "enterprise_adoption": adoption,
        })
    if entries and not date_count:
        raise ValueError("Feed entries lack usable publication timestamps")
    return items

# Anthropic does not expose a native newsroom RSS feed. Read its public, dated
# listing and, for potentially fresh entries only, the publisher's article metadata.
ANTHROPIC_NEWSROOM = "https://www.anthropic.com/news"
MAX_HTML_BYTES = 6_000_000
ANTHROPIC_HOSTS = {"anthropic.com", "www.anthropic.com"}

class NewsroomListing(HTMLParser):
    """Extract semantic listing rows, not volatile CSS class names or global dates."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.li_depth = 0
        self.anchor = None
        self.capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li":
            if self.row is None and "data-listing-row" in attrs:
                self.row = {"title": "", "url": "", "excerpt": "", "date": ""}
                self.li_depth = 1
            elif self.row is not None:
                self.li_depth += 1
        if self.row is None:
            return
        if tag == "a":
            self.anchor = attrs.get("href", "")
        if self.capture is None and tag in {"h3", "p", "time"}:
            self.capture = {"tag": tag, "href": self.anchor, "parts": []}

    def handle_data(self, data):
        if self.capture is not None:
            self.capture["parts"].append(data)

    def handle_endtag(self, tag):
        if self.row is None:
            return
        if self.capture is not None and self.capture["tag"] == tag:
            value = re.sub(r"\s+", " ", "".join(self.capture["parts"])).strip()
            href = self.capture["href"]
            if tag == "h3" and href and value and not self.row["title"]:
                self.row["title"], self.row["url"] = value, href
            elif tag == "p" and href == self.row["url"] and not self.row["excerpt"]:
                self.row["excerpt"] = value
            elif tag == "time" and not self.row["date"]:
                self.row["date"] = value
            self.capture = None
        if tag == "a":
            self.anchor = None
        if tag == "li":
            self.li_depth -= 1
            if self.li_depth == 0:
                if self.row["title"] and self.row["url"] and self.row["date"]:
                    self.rows.append(self.row)
                self.row = None
                self.anchor = None
                self.capture = None

class ArticleMetadata(HTMLParser):
    """Read only publication metadata; modified dates do not renew headlines."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.published = []
        self.ld = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("property") or attrs.get("name") or attrs.get("itemprop")) in {
            "article:published_time", "datePublished",
        }:
            if attrs.get("content"):
                self.published.append(attrs["content"])
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.ld = []

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)

    def handle_endtag(self, tag):
        if tag != "script" or self.ld is None:
            return
        try:
            obj = json.loads("".join(self.ld))
            def visit(value):
                if isinstance(value, list):
                    for i in value: visit(i)
                elif isinstance(value, dict):
                    types = value.get("@type", [])
                    if isinstance(types, str): types = [types]
                    if any(t in {"Article", "NewsArticle", "BlogPosting"} for t in types):
                        date = value.get("datePublished")
                        if isinstance(date, str): self.published.append(date)
                    if "@graph" in value: visit(value["@graph"])
            visit(obj)
        except (ValueError, TypeError):
            pass
        self.ld = None

def newsroom_day(text):
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
        try: return datetime.strptime(text.strip(), fmt).date()
        except ValueError: pass
    return None

def parse_newsroom_listing(raw):
    p = NewsroomListing()
    p.feed(raw.decode("utf-8", errors="replace"))
    rows, seen = [], set()
    for row in p.rows:
        day = newsroom_day(row["date"])
        url = canonical(urljoin(ANTHROPIC_NEWSROOM, row["url"]))
        if not day or not url or urlsplit(url).hostname not in ANTHROPIC_HOSTS:
            continue
        if url in seen: continue
        seen.add(url)
        rows.append({**row, "url": url, "day": day})
    if not rows:
        raise ValueError("No dated Anthropic newsroom rows; listing may have changed")
    return rows

def newsroom_item(row, article_html, now):
    day = row["day"]
    parser = ArticleMetadata()
    if article_html:
        parser.feed(article_html.decode("utf-8", errors="replace"))
    # Prefer exact publisher metadata. Midnight UTC matching the listed date is
    # treated as date-only rather than claiming a local publication time.
    published = next((t for value in parser.published if (t := timestamp(value)) is not None), None)
    precise = published is not None and not (
        published.date() == day and published.hour == published.minute == published.second == 0
    )
    if published is None:
        # The visible publisher date is trusted; using UTC midnight is a
        # conservative cutoff and never promotes a stale article based on crawl time.
        published = datetime.combine(day, datetime.min.time(), UTC)
    if not (now - WINDOW < published <= now + timedelta(minutes=10)):
        return None
    title = clean(row["title"])
    context = " ".join(clean(row["excerpt"]).split()[:70])
    adoption = enterprise_adoption(title, context)
    return {
        "id": sha256(row["url"].encode()).hexdigest()[:20],
        "url": row["url"], "title": title, "source": "Anthropic",
        "_evidence": source_evidence(row["excerpt"], title, "Anthropic"),
        "sources": ["Anthropic"], "published_at": iso(published),
        "category": category(title, context, adoption), "date_precision": "time" if precise else "date",
        "enterprise_adoption": adoption,
    }

def read_anthropic_page(url):
    # Never follow an untrusted destination from newsroom markup.
    if urlsplit(url).hostname not in ANTHROPIC_HOSTS:
        raise ValueError("Unexpected newsroom domain")
    req = Request(url, headers={"User-Agent": "ExtremeBrainNewsDesk/1.0 (news reader)",
                                "Accept": "text/html,application/xhtml+xml"})
    with urlopen(req, timeout=20) as response:
        if urlsplit(response.geturl()).hostname not in ANTHROPIC_HOSTS:
            raise ValueError("Unexpected newsroom redirect")
        raw = response.read(MAX_HTML_BYTES + 1)
    if len(raw) > MAX_HTML_BYTES:
        raise ValueError("Newsroom page exceeds size limit")
    return raw

def fetch_anthropic_newsroom(now):
    rows = parse_newsroom_listing(read_anthropic_page(ANTHROPIC_NEWSROOM))
    # Only request articles whose official date could be in the rolling window.
    candidates = [r for r in rows if (now - WINDOW).date() <= r["day"] <= now.date()][:20]
    def detail(row):
        try:
            page = read_anthropic_page(row["url"])
        except Exception as exc:
            # A visible publisher date is still usable; no guessed timestamp and no retry loop.
            print(f"::warning::Anthropic article metadata unavailable ({type(exc).__name__}); using date-only cutoff")
            page = None
        return newsroom_item(row, page, now)
    with ThreadPoolExecutor(max_workers=4) as pool:
        items = [i for i in pool.map(detail, candidates) if i is not None]
    print(f"Anthropic Newsroom: {len(rows)} dated listing rows verified, {len(candidates)} recent candidates inspected")
    return items

def fetch(spec, now):
    name, url = spec
    try:
        if name == "Anthropic Newsroom":
            return name, fetch_anthropic_newsroom(now), None
        req = Request(url, headers={"User-Agent": "ExtremeBrainNewsDesk/1.0 (RSS reader)",
                                    "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml, */*"})
        with urlopen(req, timeout=20) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES: raise ValueError("Feed exceeds size limit")
        items = parse_feed(raw, name, now)
        return name, items, None
    except Exception as exc:
        # Never log private feed URLs, HTTP exception messages or response bodies.
        return name, [], type(exc).__name__

def words(title):
    return set(re.findall(r"[a-z0-9]{3,}", title.casefold())) - STOP

def duplicate(a, b):
    if a["url"] == b["url"]: return True
    x, y = words(a["title"]), words(b["title"])
    if not x or not y: return False
    return x == y or (len(x & y) >= 4 and len(x & y) / len(x | y) >= 0.68)

def fresh(item, now):
    dt = timestamp(item["published_at"])
    return dt is not None and now - WINDOW < dt <= now + timedelta(minutes=10)

def publication_item(item):
    """Retain link metadata and validated original summaries, never publisher prose."""
    keys = ("id", "url", "title", "source", "sources", "published_at", "category", "date_precision")
    a = {k: item[k] for k in keys if k in item}
    if summarize.valid_summary(item.get("ai_summary")):
        a["ai_summary"] = item["ai_summary"]
    attempt = item.get("summary_attempt", "")
    if isinstance(attempt, str) and re.fullmatch(r"[0-9a-f]{64}", attempt):
        a["summary_attempt"] = attempt
    adoption = is_enterprise(item)
    a["enterprise_adoption"] = adoption
    if adoption and a["category"] != CATEGORIES[1]:
        a["category"] = category(a["title"], item.get("excerpt", ""), True)
    return a

def merge(previous, incoming, now):
    result = [publication_item(a) for a in previous if fresh(a, now)]
    for new in sorted(incoming, key=lambda a: (a["published_at"], a["url"])):
        if not fresh(new, now): continue
        old = next((a for a in result if duplicate(a, new)), None)
        if old is None:
            result.append(publication_item(new))
        else:
            # Keep the first article's identity, date and link; a later duplicate never
            # renews its lifetime. Independent source names are useful corroboration.
            old["sources"] = sorted(set(old["sources"]) | set(new["sources"]))
            if old["url"] == new["url"]:
                if is_enterprise(new):
                    old["enterprise_adoption"] = True
                    if old["category"] != CATEGORIES[1]:
                        old["category"] = category(old["title"], "", True)
                if new["category"] == CATEGORIES[1]:
                    old["category"] = CATEGORIES[1]
    return sorted(result, key=lambda a: (a["published_at"], a["id"]), reverse=True)

def score(item, now):
    age = max(0, (now - timestamp(item["published_at"])).total_seconds() / 3600)
    # Relevance and corroboration complement recency rather than replacing it.
    return ((24 - age) * 0.8 + (5 if item["source"] in PRIMARY else 3)
            + min(len(item["sources"]) - 1, 3) * 4
            + (3 if TOPIC.search(item["title"]) else 0)
            + (5 if RISK.search(item["title"]) else 0)
            + (5 if is_enterprise(item) else 0))

def curate(items, now):
    valid = []
    for article in items:
        if not fresh(article, now):
            continue
        valid.append(publication_item(article))
    output = []
    for cat in CATEGORIES:
        group = sorted((a for a in valid if a["category"] == cat),
                       key=lambda a: (score(a, now), a["published_at"], a["id"]), reverse=True)
        # Retain the day's eligible coverage, with a generous safety ceiling.
        output.extend(group[:40])
    return output

def urgent(item):
    # Never call a keyword alone breaking news. Require two distinct trusted publishers.
    return len(set(item["sources"])) >= 2 and bool(URGENT.search(item["title"]))

def load_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default

def save_json(path, data):
    body = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path.exists() and path.read_text() == body: return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(body)
    temp.replace(path)

def display_date(s, precision="time"):
    if precision == "date":
        return timestamp(s).strftime("%b. %d, %Y").replace(" 0", " ")
    return timestamp(s).astimezone(CENTRAL).strftime("%b. %d · %I:%M %p CT").replace(" 0", " ")

def editorial_summaries():
    """Explicitly supplied, reviewed editorial material overrides AI summaries.
    Authorized summaries must include display credit and a recorded permission reference.
    The repository editor is responsible for confirming permission and its conditions.
    """
    records = load_json(ROOT / "scripts" / "editorial-summaries.json", {"items": []})
    result = {}
    for record in records["items"]:
        url = record["url"]
        text = record["summary"].strip()
        kind = record["kind"]
        if canonical(url) != url or url in result or not text or len(text) > 500:
            raise ValueError("Invalid editorial summary URL or text")
        if kind == "original":
            credit = "Extreme Brain summary"
        elif kind == "authorized" and record.get("credit", "").strip() and record.get("permission", "").strip():
            credit = record["credit"].strip()
        else:
            raise ValueError("Editorial summary requires original authorship or documented permission and credit")
        result[url] = (text, credit)
    return result

def render_article(item, lead=False, editorial=None):
    esc = lambda t: escape(t, quote=True)
    tag = ("Lead story" if lead else "Developing" if urgent(item)
           else "Enterprise AI" if item["category"] == CATEGORIES[2] and is_enterprise(item)
           else item["category"])
    source = esc(item["source"])
    home = SOURCE_HOME.get(item["source"])
    source_label = (f'<a class="source-link" href="{esc(home)}" target="_blank" rel="noopener noreferrer" '
                    f'aria-label="{source} homepage (opens in a new tab)">{source}</a>' if home else source)
    description = ""
    if editorial:
        summary, credit = editorial
        description = f'          <p>{esc(summary)} <span class="summary-credit">— {esc(credit)}</span></p>\n'
    elif summarize.valid_summary(item.get("ai_summary")):
        description = f'          <p>{esc(item["ai_summary"])} <span class="summary-credit">— Extreme Brain AI summary</span></p>\n'
    return (f'        <article class="story{" lead" if lead else ""}">\n'
            f'          <div class="eyebrow">{esc(tag)}</div>\n'
            f'          <h3><a href="{esc(item["url"])}" target="_blank" rel="noopener noreferrer">{esc(item["title"])}</a></h3>\n'
            f'{description}'
            f'          <div class="story-footer"><span class="source">{source_label} <span class="source-separator">·</span> {esc(display_date(item["published_at"], item.get("date_precision", "time")))}</span>'
            f'<a class="read-more" href="{esc(item["url"])}" target="_blank" rel="noopener noreferrer" aria-label="{esc("Read more: "+item["title"]+" (opens in a new tab)")}">Read More… <span aria-hidden="true">↗</span></a></div>\n'
            '        </article>')

def render(items, now):
    template = (ROOT / "index.html").read_text()
    start, end = "<!-- NEWS-START -->", "<!-- NEWS-END -->"
    if template.count(start) != 1 or template.count(end) != 1:
        raise ValueError("Newspaper template markers missing")
    summaries = editorial_summaries()
    cols = ['  <div class="paper-grid">']
    for i, cat in enumerate(CATEGORIES):
        group = [a for a in items if a["category"] == cat]
        cols.append(f'      <section class="column" aria-labelledby="section-{i+1}">\n        <h2 class="section-title" id="section-{i+1}">{escape(cat)}</h2>')
        if not group:
            cols.append('        <p class="source">No qualifying stories in the past 24 hours.</p>')
        for j, item in enumerate(group): cols.append(render_article(item, i == 0 and j == 0, summaries.get(item["url"])))
        cols.append('      </section>')
    cols.append('  </div>')
    html = template.split(start)[0] + start + "\n" + "\n".join(cols) + "\n  " + end + template.split(end)[1]
    local_time = now.astimezone(CENTRAL)
    html = re.sub(r'<div class="edition">.*?</div>',
                  f'<div class="edition"><h2>Last 24 Hours</h2><time datetime="{iso(now)}">Updated {local_time.strftime("%b %d, %I:%M %p").replace(" 0", " ")} CT</time></div>',
                  html, count=1, flags=re.S)
    if html.count('<section class="column"') != 3 or html.count('class="read-more"') != len(items):
        raise ValueError("Newspaper output verification failed")
    if SITE.exists(): shutil.rmtree(SITE)
    SITE.mkdir()
    (SITE / "index.html").write_text(html)
    # The browser checks this small publication marker, not an RSS feed.
    save_json(SITE / "edition.json", {"edition": iso(now)})
    for path in ("assets", "CNAME", "favicon.ico", "favicon.png", "apple-touch-icon.png", "commentary"):
        src = ROOT / path
        if src.is_dir(): shutil.copytree(src, SITE / path)
        elif src.is_file(): shutil.copy2(src, SITE / path)
    required = ("index.html", "edition.json", "CNAME", "favicon.ico", "favicon.png", "apple-touch-icon.png", "assets/brain-in-a-jar.webp", "assets/auto-refresh.js")
    if not all((SITE / p).is_file() for p in required):
        raise ValueError("Required branding asset missing; refusing incomplete deployment")

def outputs(publish, reason):
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a") as f: f.write(f"publish={str(publish).lower()}\nreason={reason}\n")
    print(f"publish={publish} ({reason})")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("collect", "curate", "publish", "force"), default="publish")
    args = ap.parse_args()
    now = datetime.now(UTC)
    feeds = list(PUBLIC_FEEDS)
    alert = os.environ.get("GOOGLE_ALERTS_FEED", "").strip()
    if alert:
        parsed = urlsplit(alert)
        if parsed.scheme != "https" or parsed.hostname not in {"google.com", "www.google.com"} or not parsed.path.startswith("/alerts/feeds/"):
            raise SystemExit("GOOGLE_ALERTS_FEED is not a valid HTTPS Google Alerts feed")
        feeds.insert(0, ("Google Alerts", alert))
    else:
        print("::warning::Google Alerts repository secret is not set; using supplementary publisher feeds only.")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda spec: fetch(spec, now), feeds))
    incoming = []
    successes = 0
    for name, items, err in results:
        if err:
            print(f"::warning::{name} feed unavailable ({err})")
        else:
            successes += 1
            incoming.extend(items)
            print(f"{name}: {len(items)} eligible articles")
    if not successes:
        raise SystemExit("All feeds unavailable: last successful edition retained; no state changes.")
    prior = load_json(STATE, {"items": []})
    former = load_json(SNAPSHOT, {"items": [], "deployed": False})
    merged = merge(prior["items"], incoming, now)
    ranked = curate(merged, now)
    old_items = former.get("items", [])
    old_ids = {a["id"] for a in old_items}
    expired = any(not fresh(a, now) for a in old_items)
    priority = any(urgent(a) and a["id"] not in old_ids for a in ranked)
    initial = not former.get("deployed", False)
    due = args.mode in {"publish", "force"} or expired or priority
    # Generative work only on publication runs; one capped batch, no retries within a run.
    key = os.environ.get("EXTREME_BRAIN_OPENAI_API_KEY", "").strip()
    if alert and due and key:
        # Enrich only stories selected for publication, in rank order.
        manual = editorial_summaries()
        selected = {item["id"] for item in ranked}
        state_by_id = {item["id"]: item for item in merged if item["id"] in selected}
        targets = [state_by_id[item["id"]] for item in ranked]
        count = summarize.enrich(targets, incoming, manual, key)
        print(f"Editorial summaries generated: {count}")
        ranked = curate(merged, now)
    save_json(STATE, {"items": merged})
    # Internal attempt hashes must not alone trigger an edition update.
    def public_view(items):
        return [{k: v for k, v in item.items() if k != "summary_attempt"} for item in items]
    different = public_view(ranked) != public_view(old_items)
    if not alert:
        outputs(False, "Google Alerts secret not configured; collection-only setup mode")
        return
    if not due:
        outputs(False, "collection/curation complete; hourly publication not due")
        return
    if initial and not ranked:
        outputs(False, "no fresh eligible stories; original edition retained until first live edition")
        return
    if not different and not initial and args.mode != "force":
        outputs(False, "no editorial changes")
        return
    render(ranked, now)
    # The workflow records this only after Pages actually deploys successfully.
    save_json(ROOT / "news" / "next-published.json", {"items": public_view(ranked), "deployed": True})
    outputs(True, "priority" if priority else "expired stories" if expired else "scheduled edition")

if __name__ == "__main__":
    main()

