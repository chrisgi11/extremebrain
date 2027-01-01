"""Extreme Brain's deterministic, rolling news desk. Python standard library only."""
from __future__ import annotations
import argparse
import codecs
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
import subprocess
import sys
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit, urljoin
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "news" / "state.json"
SITE = ROOT / "_site"
SNAPSHOT = ROOT / "news" / "published.json"
UTC = timezone.utc
CENTRAL = ZoneInfo("America/Chicago")
WINDOW = timedelta(hours=24)
MAX_BYTES = 3_000_000
GOOGLE_NEWS_NAME = "Google News"
GOOGLE_NEWS_FEED = (
    "https://news.google.com/rss/search?q=AI%20OR%20%22artificial%20intelligence%22"
    "%20OR%20%22rogue%20agent%22%20OR%20%22enterprise%20AI%22%20OR%20%22corporate%20AI%22"
    "%20OR%20ChatGPT%20OR%20Claude%20OR%20Gemini&hl=en-US&gl=US&ceid=US%3Aen"
)
PUBLIC_FEEDS = (
    (GOOGLE_NEWS_NAME, GOOGLE_NEWS_FEED),
    ("Ars Technica", "https://arstechnica.com/ai/feed/"),
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("MIT Technology Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
    ("MIT News", "https://news.mit.edu/rss/topic/artificial-intelligence2"),
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Anthropic Newsroom", "https://www.anthropic.com/news"),
    ("CIO", "https://www.cio.com/feed/"),
    ("Computerworld", "https://www.computerworld.com/index.rss"),
    ("InformationWeek", "https://www.informationweek.com/rss.xml"),
)
ENTERPRISE_FEEDS = {"CIO", "Computerworld", "InformationWeek"}
# Chris's editorial policy: explicitly excluded publisher domains (including subdomains).
EXCLUDED_DOMAINS = {"theverge.com", "wired.com", "jacobin.com", "wsj.com", "newscientist.com", "natesilver.net"}
# Known publisher names/homepages and corroboration signals, NOT an intake allowlist.
TRUSTED = {
    "arstechnica.com": "Ars Technica",
    "techcrunch.com": "TechCrunch",
    "technologyreview.com": "MIT Technology Review", "mit.edu": "MIT News",
    "openai.com": "OpenAI", "deepmind.google": "Google DeepMind",
    "anthropic.com": "Anthropic", "blog.google": "Google", "reuters.com": "Reuters",
    "apnews.com": "Associated Press", "bbc.com": "BBC", "bbc.co.uk": "BBC",
    "ft.com": "Financial Times",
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
    "foxnews.com": "Fox News", "sfchronicle.com": "San Francisco Chronicle", "techspot.com": "TechSpot",
}
# Publisher homepages are explicit, trusted HTTPS destinations, not arbitrary article origins.
SOURCE_HOME = {
    "Ars Technica": "https://arstechnica.com/",
    "TechCrunch": "https://techcrunch.com/",
    "MIT Technology Review": "https://www.technologyreview.com/", "MIT News": "https://news.mit.edu/",
    "OpenAI": "https://openai.com/", "Google DeepMind": "https://deepmind.google/",
    "Anthropic": "https://www.anthropic.com/", "Google": "https://blog.google/",
    "Reuters": "https://www.reuters.com/", "Associated Press": "https://apnews.com/",
    "BBC": "https://www.bbc.com/", "Financial Times": "https://www.ft.com/",
    "Bloomberg": "https://www.bloomberg.com/",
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
    "Fox News": "https://www.foxnews.com/", "San Francisco Chronicle": "https://www.sfchronicle.com/",
    "TechSpot": "https://www.techspot.com/",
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

PREVIEW_WORD_LIMIT = 22
PREVIEW_LOOKUP_TIMEOUT = 60
PREVIEW_LOOKUP_LIMIT = 80
PREVIEW_RETRY_INTERVAL = timedelta(hours=4)

def bounded_preview(text):
    """Retain at most the original 22-word teaser; never save the full description."""
    words = text.split()
    if len(words) < 5:
        return ""
    return " ".join(words[:PREVIEW_WORD_LIMIT]) + ("…" if len(words) > PREVIEW_WORD_LIMIT else "")

def teaser(text, title, source):
    text = clean(text)
    text = re.sub(r"^(?:Read more:|Read more|Continue reading)\s*", "", text, flags=re.I)
    if text.lower().startswith(title.lower()):
        text = text[len(title):].strip(" -–—:|")
    if not text or text.casefold() in {title.casefold(), source.casefold()}:
        return ""
    return bounded_preview(text)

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

def domain_matches(host, domains):
    return any(host == domain or host.endswith("." + domain) for domain in domains)

def public_host(host):
    """Validate a DNS-shaped public link destination without fetching or resolving it."""
    try:
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
    except (AttributeError, UnicodeError, ValueError):
        return None
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2
            or not re.fullmatch(r"[a-z][a-z0-9-]*", labels[-1])
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
            or labels[-1] in {"local", "localhost", "internal", "test", "invalid",
                              "example", "onion", "lan", "home", "arpa"}):
        return None
    return host

# Google search/redirect links are not publisher article destinations.
GOOGLE_REDIRECT_HOSTS = {"google.com", "www.google.com", "news.google.com",
                         "alerts.google.com", "feedproxy.google.com"}

def canonical_result(raw):
    try:
        raw = unescape(raw).strip()
        if re.search(r"[\x00-\x20\x7f\\]", raw):
            return None, "invalid_url"
        p = urlsplit(raw)
        if p.hostname in {"www.google.com", "google.com"} and p.path == "/url":
            if p.scheme != "https" or p.username or p.password or p.port not in {None, 443}:
                return None, "invalid_url"
            query = dict(parse_qsl(p.query))
            raw = query.get("url") or query.get("q") or ""
            if not raw or re.search(r"[\x00-\x20\x7f\\]", raw):
                return None, "invalid_url"
            p = urlsplit(raw)
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            return None, "invalid_url"
        if p.port not in {None, 80 if p.scheme == "http" else 443}:
            return None, "invalid_url"
        host = public_host(p.hostname)
        if not host:
            return None, "invalid_url"
        if domain_matches(host, EXCLUDED_DOMAINS):
            return None, "excluded_publisher"
        if host in GOOGLE_REDIRECT_HOSTS:
            return None, "unresolved_google_link"
        params = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                  if not k.lower().startswith("utm_") and k.lower() not in
                  {"fbclid", "gclid", "mc_cid", "mc_eid", "ocid", "ref", "ref_src", "srsltid"}]
        return urlunsplit(("https", host, p.path or "/", urlencode(params), "")), None
    except (TypeError, ValueError, AttributeError, UnicodeError):
        return None, "invalid_url"

def canonical(raw):
    return canonical_result(raw)[0]

def google_news_article(raw):
    """Accept only opaque article identifiers on Google's News HTTPS origin."""
    try:
        if re.search(r"[\x00-\x20\x7f\\]", raw):
            return None
        p = urlsplit(raw)
        if (p.scheme != "https" or p.hostname != "news.google.com"
                or p.username is not None or p.password is not None or p.port not in (None, 443)
                or not re.fullmatch(r"/(?:rss/articles|articles|read)/[A-Za-z0-9_-]{1,2048}", p.path)):
            return None
        return urlunsplit(("https", "news.google.com", p.path, "", ""))
    except (TypeError, ValueError, AttributeError):
        return None

def google_news_publisher(raw):
    """Validate Google's RSS source URL and retain only the publisher origin."""
    url, rejection = canonical_result(raw)
    if not url:
        return None, rejection
    host = urlsplit(url).hostname
    if public_host(urlsplit(raw).hostname) != host:
        return None, "invalid_url"
    return f"https://{host}/", None

def publisher(url):
    host = public_host(urlsplit(url).hostname or "")
    if not host or domain_matches(host, EXCLUDED_DOMAINS) or host in GOOGLE_REDIRECT_HOSTS:
        return None
    for domain in sorted(TRUSTED, key=len, reverse=True):
        if domain_matches(host, {domain}):
            return TRUSTED[domain]
    # For unfamiliar publishers, use the actual domain instead of trusting arbitrary
    # source labels in RSS metadata. This keeps attribution and homepage links honest.
    return host.removeprefix("www.")

def valid_source_names(sources):
    return {name for name in sources if isinstance(name, str) and (
        name in SOURCE_HOME or (public_host(name) == name and publisher("https://" + name) == name)
    )}

def recognized_sources(item):
    # Only recognized, distinct publishers count for urgent/priority corroboration.
    return set(item["sources"]) & set(SOURCE_HOME)

def item_publisher_url(item):
    """Keep the regular direct-URL policy; a Google News link requires its recorded source origin."""
    url = canonical(item["url"])
    if url:
        return url
    if google_news_article(item["url"]) != item["url"]:
        return None
    origin, _ = google_news_publisher(item.get("publisher_url", ""))
    return origin if origin == item.get("publisher_url") else None

def source_home(item):
    url = item_publisher_url(item)
    if not url or publisher(url) != item["source"]:
        return None
    return SOURCE_HOME.get(item["source"]) or "https://" + urlsplit(url).hostname + "/"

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

class NullByteFeedError(ValueError):
    """A feed contains at least one forbidden NUL byte (0x00)."""

def xml_encoding(raw, nul_count=0):
    """Report an XML encoding signal, not arbitrary feed text or an HTTP URL."""
    # Check four-byte signatures first, since UTF-32LE shares the UTF-16LE BOM.
    signatures = (
        (b"\xff\xfe\x00\x00", "UTF-32LE (BOM)"),
        (b"\x00\x00\xfe\xff", "UTF-32BE (BOM)"),
        (b"\xff\xfe", "UTF-16LE (BOM)"),
        (b"\xfe\xff", "UTF-16BE (BOM)"),
        (b"\xef\xbb\xbf", "UTF-8 (BOM)"),
        (b"<\x00\x00\x00", "UTF-32LE (byte pattern)"),
        (b"\x00\x00\x00<", "UTF-32BE (byte pattern)"),
    )
    for signature, label in signatures:
        if raw.startswith(signature):
            return label
    if len(raw) >= 4:
        if raw.startswith(b"<\x00") and raw[2] != 0 and raw[3] == 0:
            return "UTF-16LE (byte pattern)"
        if raw.startswith(b"\x00<") and raw[2] == 0 and raw[3] != 0:
            return "UTF-16BE (byte pattern)"
    declaration = re.match(rb"<\?xml\s[^?]{0,512}\?>", raw[:1024])
    if declaration:
        encoding = re.search(rb"""\bencoding\s*=\s*(['"])([A-Za-z][A-Za-z0-9._-]{0,63})\1""",
                             declaration.group())
        if encoding:
            try:
                # Only log a normalized, Python-recognized codec name.
                return codecs.lookup(encoding.group(2).decode("ascii")).name.upper() + " (XML declaration)"
            except LookupError:
                return "unknown (XML declaration)"
    return "unknown (NUL bytes present)" if nul_count else "UTF-8 (XML default)"

def parse_feed(raw, name, now):
    nul_count = raw.count(b"\x00")
    print(f"{name} feed encoding: {xml_encoding(raw, nul_count)}, nul_bytes={nul_count}")
    if nul_count:
        raise NullByteFeedError("Feed contains NUL bytes")
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsafe feed XML")
    root = ET.fromstring(raw)
    if local(root.tag).lower() not in {"rss", "feed", "rdf"}:
        raise ValueError("Not an RSS or Atom feed")
    entries = [e for e in root.iter() if local(e.tag) in {"item", "entry"}]
    items = []
    date_count = 0
    rejected = dict(missing_or_invalid_date=0, too_old=0, future_date=0,
                    invalid_url=0, excluded_publisher=0, unresolved_google_link=0,
                    invalid_title=0, off_topic=0)
    for entry in entries:
        dt = timestamp(field(entry, *STAMP_KEYS))
        if not dt:
            rejected["missing_or_invalid_date"] += 1
            continue
        date_count += 1
        if dt <= now - WINDOW:
            rejected["too_old"] += 1
            continue
        if dt > now + timedelta(minutes=10):
            rejected["future_date"] += 1
            continue
        url, rejection = canonical_result(link(entry))
        source_label = ""
        publisher_url = None
        if name == GOOGLE_NEWS_NAME:
            metadata = next((c for c in entry if local(c.tag) == "source"), None)
            if metadata is not None:
                source_label = clean("".join(metadata.itertext()))
                publisher_url, source_rejection = google_news_publisher(metadata.attrib.get("url", ""))
                if source_rejection == "excluded_publisher":
                    rejected[source_rejection] += 1
                    continue
            if not url and rejection == "unresolved_google_link" and publisher_url:
                url = google_news_article(link(entry))
        if not url:
            rejected[rejection] += 1
            continue
        google_link = google_news_article(url)
        source = publisher(publisher_url if google_link else url)
        title = clean(field(entry, "title"))
        if source_label and title.casefold().endswith((" - " + source_label).casefold()):
            title = title[:-(len(source_label) + 3)].strip()
        if not title or len(title) > 300:
            rejected["invalid_title"] += 1
            continue
        summary = field(entry, "summary", "description", "content")
        # Google News descriptions usually repeat the headline/source or list other stories,
        # not a publisher-authored preview. Do not misrepresent those as article summaries.
        if name == GOOGLE_NEWS_NAME:
            summary = ""
        # Use a bounded portion of the publisher's feed metadata for classification.
        context = " ".join(clean(summary).split()[:70])
        combined = title + " " + context
        if name == "Google Alerts" and not (TOPIC.search(combined) or AI_TERMS.search(combined)):
            rejected["off_topic"] += 1
            continue
        if name in ENTERPRISE_FEEDS and not AI_TERMS.search(combined):
            rejected["off_topic"] += 1
            continue
        adoption = enterprise_adoption(title, context)
        item = {
            "id": sha256(url.encode()).hexdigest()[:20], "url": url,
            "title": title, "source": source, "excerpt": teaser(summary, title, source),
            "sources": [source], "published_at": iso(dt), "category": category(title, context, adoption),
            "enterprise_adoption": adoption,
        }
        if google_link:
            item["publisher_url"] = publisher_url
        items.append(item)
    # Counts only: no private feed URL, article titles, links, or response content.
    counts = ", ".join(f"{reason}={count}" for reason, count in rejected.items())
    print(f"{name} feed diagnostics: total={len(entries)}, accepted={len(items)}, {counts}")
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
        "excerpt": teaser(row["excerpt"], title, "Anthropic"),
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
            if name == GOOGLE_NEWS_NAME:
                final = urlsplit(response.geturl())
                if final.scheme != "https" or final.hostname != "news.google.com":
                    raise ValueError("Unexpected Google News feed origin")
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
    # Recheck the current source exclusions even for persisted stories: an excluded
    # publisher must disappear immediately rather than aging out over 24 hours.
    url = item_publisher_url(item)
    if not url or publisher(url) != item["source"]:
        return False
    dt = timestamp(item["published_at"])
    return dt is not None and now - WINDOW < dt <= now + timedelta(minutes=10)

def publication_item(item):
    """Retain link metadata and only a bounded public-source preview, not the raw feed."""
    keys = ("id", "url", "title", "source", "sources", "published_at", "category", "date_precision", "publisher_url")
    a = {k: item[k] for k in keys if k in item}
    a["sources"] = sorted(valid_source_names(a["sources"]) | {a["source"]})
    a["excerpt"] = bounded_preview(item.get("excerpt", ""))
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
            old["sources"] = sorted(valid_source_names(old["sources"]) | valid_source_names(new["sources"]) | {new["source"]})
            if old["url"] == new["url"]:
                if not old["excerpt"]:
                    old["excerpt"] = bounded_preview(new.get("excerpt", ""))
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
            + min(max(len(recognized_sources(item)) - 1, 0), 3) * 4
            + (3 if TOPIC.search(item["title"]) else 0)
            + (2 if item.get("excerpt") else 0)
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
    return len(recognized_sources(item)) >= 2 and bool(URGENT.search(item["title"]))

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
    """Explicitly supplied, reviewed editorial material overrides the source preview.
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

SHARE_BASE = "https://extremebrain.com/s/"

def safe_share_destination(url):
    """Only fixed, public HTTPS destinations; never redirect from request parameters."""
    try:
        if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f\\]", url):
            return False
        p = urlsplit(url)
        return (p.scheme == "https" and bool(public_host(p.hostname))
                and not domain_matches(p.hostname, {"extremebrain.com"})
                and p.username is None and p.password is None
                and p.port in (None, 443))
    except (TypeError, ValueError, AttributeError, UnicodeError):
        return False

def reserve_share_links(items, archive):
    """Extend the append-only code -> article URL registry, retaining old assignments."""
    if not isinstance(archive, dict):
        raise ValueError("Invalid short-link registry")
    result = dict(archive)
    by_url = {}
    for code, url in result.items():
        if (not re.fullmatch(r"[0-9a-f]{10,64}", code)
                or not safe_share_destination(url) or url in by_url):
            raise ValueError("Invalid or duplicate short-link registry entry")
        by_url[url] = code
    for item in sorted(items, key=lambda a: a["url"]):
        url = item["url"]
        if url in by_url:
            continue
        if (not safe_share_destination(url) or not source_home(item)
                or not (canonical(url) == url or google_news_article(url) == url)):
            # Sharing is optional: an ineligible destination cannot hold up news.
            continue
        digest = sha256(url.encode("utf-8")).hexdigest()
        for length in range(10, 65, 2):
            code = digest[:length]
            if code not in result:
                result[code] = url
                by_url[url] = code
                break
        else:
            raise ValueError("Short-link hash collision; refusing to overwrite")
    return result, by_url

def share_mailto(title, source, code):
    title = " ".join(title.split())
    source = " ".join(source.split())
    headline = f"{title} ({source})" if source else title
    short_url = SHARE_BASE + code + "/"
    return "mailto:?" + urlencode(
        {"subject": "Article from ExtremeBrain", "body": headline + "\r\n\r\n" + short_url},
        quote_via=quote)

def render_redirects(archive):
    for code, url in archive.items():
        # Reserve_share_links already validated these immutable entries.
        destination = escape(url, quote=True)
        page = SITE / "s" / code / "index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(
            '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta name="robots" content="noindex, follow">\n'
            '<title>ExtremeBrain — Article link</title>\n'
            f'<meta http-equiv="refresh" content="0; url={destination}">\n'
            '</head><body><p>Opening your article. '
            f'<a href="{destination}">Continue to the article</a> '
            'or <a href="https://extremebrain.com/">visit ExtremeBrain</a>.</p>'
            '</body></html>\n', encoding="utf-8")

def render_article(item, lead=False, editorial=None, share_code=None):
    esc = lambda t: escape(t, quote=True)
    tag = ("Lead story" if lead else "Developing" if urgent(item)
           else "Enterprise AI" if item["category"] == CATEGORIES[2] and is_enterprise(item)
           else item["category"])
    source = esc(item["source"])
    home = source_home(item)
    source_label = (f'<a class="source-link" href="{esc(home)}" target="_blank" rel="noopener noreferrer" '
                    f'aria-label="{source} homepage (opens in a new tab)">{source}</a>' if home else source)
    description = ""
    if editorial:
        summary, credit = editorial
        description = f'          <p>{esc(summary)} <span class="summary-credit">— {esc(credit)}</span></p>\n'
    elif preview := bounded_preview(item.get("excerpt", "")):
        description = f'          <p>{esc(preview)}</p>\n'
    share = ""
    if share_code:
        share = (f'<a class="share-link" href="{esc(share_mailto(item["title"], item["source"], share_code))}" '
                 f'aria-label="{esc("Share via email: " + item["title"])}">Share</a>')
    return (f'        <article class="story{" lead" if lead else ""}">\n'
            f'          <div class="eyebrow">{esc(tag)}</div>\n'
            f'          <h3><a href="{esc(item["url"])}" target="_blank" rel="noopener noreferrer">{esc(item["title"])}</a></h3>\n'
            f'{description}'
            f'          <div class="story-footer"><span class="source">{source_label} <span class="source-separator">·</span> {esc(display_date(item["published_at"], item.get("date_precision", "time")))}</span>'
            f'<a class="read-more" href="{esc(item["url"])}" target="_blank" rel="noopener noreferrer" aria-label="{esc("Read more: "+item["title"]+" (opens in a new tab)")}">Read More… <span aria-hidden="true">↗</span></a>{share}</div>\n'
            '        </article>')

def render(items, now):
    template = (ROOT / "index.html").read_text()
    start, end = "<!-- NEWS-START -->", "<!-- NEWS-END -->"
    if template.count(start) != 1 or template.count(end) != 1:
        raise ValueError("Newspaper template markers missing")
    summaries = editorial_summaries()
    registry_path = ROOT / "news" / "short-links.json"
    archive, by_url = reserve_share_links(items, load_json(registry_path, {}))
    cols = ['  <div class="paper-grid">']
    for i, cat in enumerate(CATEGORIES):
        group = [a for a in items if a["category"] == cat]
        cols.append(f'      <section class="column" aria-labelledby="section-{i+1}">\n        <h2 class="section-title" id="section-{i+1}">{escape(cat)}</h2>')
        if not group:
            cols.append('        <p class="source">No qualifying stories in the past 24 hours.</p>')
        for j, item in enumerate(group): cols.append(render_article(item, i == 0 and j == 0, summaries.get(item["url"]), by_url.get(item["url"])))
        cols.append('      </section>')
    cols.append('  </div>')
    html = template.split(start)[0] + start + "\n" + "\n".join(cols) + "\n  " + end + template.split(end)[1]
    local_time = now.astimezone(CENTRAL)
    html = re.sub(r'<div class="edition">.*?</div>',
                  f'<div class="edition"><h2>Last 24 Hours</h2><time datetime="{iso(now)}">{local_time.strftime("%b %d, %I:%M %p").replace(" 0", " ")} CT</time></div>',
                  html, count=1, flags=re.S)
    share_count = sum(a["url"] in by_url for a in items)
    if (html.count('<section class="column"') != 3 or html.count('class="read-more"') != len(items)
            or html.count('class="share-link"') != share_count or html.count('href="mailto:?') != share_count):
        raise ValueError("Newspaper output verification failed")
    if SITE.exists(): shutil.rmtree(SITE)
    SITE.mkdir()
    (SITE / "index.html").write_text(html)
    render_redirects(archive)
    # The browser checks this small publication marker, not an RSS feed.
    save_json(SITE / "edition.json", {"edition": iso(now)})
    for path in ("assets", "CNAME", "favicon.ico", "favicon.png", "apple-touch-icon.png", "commentary"):
        src = ROOT / path
        if src.is_dir(): shutil.copytree(src, SITE / path)
        elif src.is_file(): shutil.copy2(src, SITE / path)
    required = ("index.html", "edition.json", "CNAME", "favicon.ico", "favicon.png", "apple-touch-icon.png", "assets/brain-in-a-jar.webp", "assets/auto-refresh.js")
    if not all((SITE / p).is_file() for p in required):
        raise ValueError("Required branding asset missing; refusing incomplete deployment")
    # Persist before the Pages deployment; a failed deploy must never lose a code.
    save_json(registry_path, archive)

def outputs(publish, reason):
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a") as f: f.write(f"publish={str(publish).lower()}\nreason={reason}\n")
    print(f"publish={publish} ({reason})")

def configured_feeds(secret):
    """The existing secret may contain either an Alerts feed or a News RSS search."""
    feeds = list(PUBLIC_FEEDS)
    if not secret:
        return feeds
    error = "GOOGLE_ALERTS_FEED must be an HTTPS Google Alerts feed or Google News RSS search"
    try:
        parsed = urlsplit(secret)
        if (re.search(r"[\x00-\x20\x7f\\]", secret) or parsed.scheme != "https"
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or parsed.fragment):
            raise ValueError(error)
        if parsed.hostname in {"google.com", "www.google.com"} and parsed.path.startswith("/alerts/feeds/") and parsed.path != "/alerts/feeds/":
            return [("Google Alerts", secret), *feeds]
        if parsed.hostname == "news.google.com" and parsed.path == "/rss/search":
            queries = [v for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k == "q"]
            if len(queries) == 1 and queries[0].strip():
                # Override the default public search rather than fetching two copies.
                return [(name, secret if name == GOOGLE_NEWS_NAME else url) for name, url in feeds]
    except (ValueError, TypeError):
        raise ValueError(error) from None
    raise ValueError(error)

def trim_preview_attempts(previous, items):
    """Keep retry bookkeeping only for current stories still missing previews."""
    if not isinstance(previous, dict):
        return {}
    missing = {item["id"] for item in items if not item.get("excerpt")}
    return {key: at for key, at in previous.items()
            if key in missing and isinstance(at, str) and timestamp(at) is not None}

def preview_candidates(ranked, attempts, now):
    candidates = []
    for item in ranked:
        if (item.get("excerpt") or not item.get("publisher_url")
                or google_news_article(item["url"]) != item["url"] or not fresh(item, now)):
            continue
        last = timestamp(attempts.get(item["id"], ""))
        if last is not None and now - PREVIEW_RETRY_INTERVAL < last <= now:
            continue
        candidates.append(item)
    return candidates[:PREVIEW_LOOKUP_LIMIT]

def enrich_previews(ranked, merged, attempts, now):
    """Best-effort enrichment; the subprocess has a hard wall-clock budget.

    Capture per-publisher completed results even after timeout, never print their text,
    and record attempted IDs to avoid repeated requests during collection runs.
    """
    candidates = preview_candidates(ranked, attempts, now)
    if not candidates:
        return
    requested = {item["id"]: item for item in candidates}
    for item_id in requested:
        attempts[item_id] = iso(now)
    # Only public headline/link metadata is sent. The worker does not inherit the
    # workflow's secrets, tokens, proxy settings or other environment variables.
    payload = [{k: item[k] for k in ("id", "url", "title", "source", "published_at", "publisher_url")}
               for item in candidates]
    try:
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "preview_enrichment.py")],
                                input=json.dumps(payload).encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env={"PATH": os.defpath, "PYTHONUTF8": "1"},
                                cwd=ROOT, timeout=PREVIEW_LOOKUP_TIMEOUT, check=False)
        output = result.stdout
        if result.returncode != 0:
            print("::warning::Preview worker exited early; using completed results only.")
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
        print("::warning::Preview lookup time budget exhausted; using completed results only.")
    except Exception as exc:
        print(f"::warning::Preview lookup unavailable ({type(exc).__name__}); continuing publication.")
        return
    counts = {"rss": 0, "sitemap": 0}
    merged_by_id = {item["id"]: item for item in merged}
    for line in output.splitlines():
        try:
            record = json.loads(line)
            if not isinstance(record, dict) or record.get("method") not in counts:
                continue
            item = requested.get(record.get("id"))
            if item is None or item.get("excerpt") or not isinstance(record.get("excerpt"), str):
                continue
            text = bounded_preview(clean(record["excerpt"]))
            if not text:
                continue
            item["excerpt"] = text
            if item["id"] in merged_by_id:
                merged_by_id[item["id"]]["excerpt"] = text
            counts[record["method"]] += 1
        except (ValueError, TypeError, AttributeError):
            continue
    print(f"Preview enrichment: attempted={len(requested)}, restored={sum(counts.values())}, "
          f"rss={counts['rss']}, sitemap={counts['sitemap']}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("collect", "curate", "publish", "force"), default="publish")
    args = ap.parse_args()
    now = datetime.now(UTC)
    secret = os.environ.get("GOOGLE_ALERTS_FEED", "").strip()
    try:
        feeds = configured_feeds(secret)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if not secret:
        print("::warning::RSS feed repository secret is not set; collecting public feeds only.")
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
    attempts = trim_preview_attempts(prior.get("preview_attempts", {}), merged)
    if secret and due and ranked:
        # Enrich already-selected stories; never hold articles or alter this edition's
        # selection because an optional preview could not be recovered.
        try:
            enrich_previews(ranked, merged, attempts, now)
        except Exception as exc:
            print(f"::warning::Optional preview enrichment failed ({type(exc).__name__}); continuing publication.")
    save_json(STATE, {"items": merged, "preview_attempts": trim_preview_attempts(attempts, merged)})
    different = ranked != old_items
    if not secret:
        outputs(False, "RSS feed secret not configured; collection-only setup mode")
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
    save_json(ROOT / "news" / "next-published.json", {"items": ranked, "deployed": True})
    outputs(True, "priority" if priority else "expired stories" if expired else "scheduled edition")

if __name__ == "__main__":
    main()
