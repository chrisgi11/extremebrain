"""Read-only experiment: retrieve publicly advertised publisher previews without AI."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from html.parser import HTMLParser
from io import BytesIO
import gzip
from http.client import HTTPSConnection
from ipaddress import ip_address
import json
import re
import socket
import ssl
import unicodedata
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as ET

import news_pipeline as n

AGENT = "ExtremeBrainNewsDesk"
USER_AGENT = AGENT + "/1.0 (public RSS and metadata reader)"
TIMEOUT = 5
HEAD_LIMIT = 384_000
FEED_LIMIT = 2_000_000
REDIRECTS = {301, 302, 303, 307, 308}
TLS = ssl.create_default_context()

def host_key(host):
    return (n.public_host(host) or "").removeprefix("www.")

def allowed(url, expected):
    """HTTPS only and exactly the expected origin host (optionally with/without www)."""
    try:
        if re.search(r"[\x00-\x20\x7f\\]", url):
            return False
        p = urlsplit(url)
        host = n.public_host(p.hostname)
        return bool(host and host_key(host) == host_key(expected)
                    and p.scheme == "https" and p.port in (None, 443)
                    and p.username is None and p.password is None
                    and not n.domain_matches(host, n.EXCLUDED_DOMAINS))
    except (TypeError, ValueError):
        return False

def public_ip(value):
    ip = ip_address(value)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified
            and not (ip.version == 6 and ip.ipv4_mapped is not None))

class PinnedHTTPS(HTTPSConnection):
    def connect(self):
        # Resolve once; connect only to a checked IP and verify TLS for the original host.
        addresses = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(
            self.host, 443, type=socket.SOCK_STREAM)))
        if not addresses or any(not public_ip(ip) for ip in addresses):
            raise ValueError("non-public DNS result")
        last = None
        for ip in addresses[:2]:
            raw = None
            try:
                raw = socket.create_connection((ip, 443), self.timeout)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError as exc:
                last = exc
                if raw:
                    raw.close()
        raise last or OSError("could not connect")

def read_once(url, expected, limit, head=False):
    if not allowed(url, expected):
        raise ValueError("unexpected destination")
    p = urlsplit(url)
    con = PinnedHTTPS(p.hostname, 443, timeout=TIMEOUT, context=TLS)
    try:
        target = (p.path or "/") + ("?" + p.query if p.query else "")
        con.request("GET", target, headers={"User-Agent": USER_AGENT,
                    "Accept": "text/html,application/rss+xml,application/atom+xml,text/xml,*/*",
                    "Accept-Encoding": "identity"})
        res = con.getresponse()
        location = res.getheader("Location", "")
        body = b""
        if res.status == 200:
            while len(body) < limit:
                data = res.read(min(16384, limit - len(body)))
                if not data:
                    break
                body += data
                if head and b"</head" in body.lower():
                    break
        return res.status, location, body
    finally:
        con.close()

def same_origin_read(url, expected, limit, head=False, obey_robots=False):
    for _ in range(3):
        if obey_robots and not can_fetch(url):
            return 0, b'', url
        status, location, raw = read_once(url, expected, limit, head)
        if status not in REDIRECTS:
            return status, raw, url
        url = urljoin(url, location)
        if not allowed(url, expected):
            break
    return 0, b"", url

@lru_cache(maxsize=128)
def robot_rules(host):
    try:
        status, raw, _ = same_origin_read("https://" + host + "/robots.txt", host, 250_000)
        if status in {404, 410}:
            return True
        if status != 200:
            return False
        parser = RobotFileParser()
        parser.parse(raw.decode("utf-8", errors="replace").splitlines())
        return parser
    except Exception:
        return False

def can_fetch(url):
    host = urlsplit(url).hostname
    rules = robot_rules(host)
    return rules is True or (rules is not False and rules.can_fetch(AGENT, url))

class Metadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fields = {}
        self.canonical = None
        self.feeds = []
        self.title = ""
        self.in_title = False
        self.finished = False
    def handle_starttag(self, tag, attrs):
        if self.finished:
            return
        a = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            name = (a.get("property") or a.get("name") or "").lower()
            if name in {"og:title", "twitter:title", "og:description", "twitter:description", "description", "og:url"} and a.get("content"):
                self.fields.setdefault(name, a["content"])
        elif tag == "link":
            rel = (a.get("rel") or "").lower().split()
            if "canonical" in rel and a.get("href"):
                self.canonical = a["href"]
            if "alternate" in rel and a.get("type", "").lower() in {"application/rss+xml", "application/atom+xml"} and a.get("href"):
                self.feeds.append(a["href"])
        elif tag == "body":
            self.finished = True
    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "head":
            self.finished = True
    def handle_data(self, data):
        if self.in_title and not self.finished:
            self.title += data

def metadata(raw):
    p = Metadata()
    p.feed(raw.decode("utf-8", errors="replace"))
    return p

def title_tokens(title):
    return re.findall(r"\w+", unicodedata.normalize("NFKC", n.clean(title)).casefold())

def titles_match(target, candidate):
    a, b = title_tokens(target), title_tokens(candidate)
    if not a or not b:
        return False
    # Permit only exact normalized titles, or a short site-brand suffix.
    if a == b:
        return True
    for separator in (" | ", " - ", " — ", " · "):
        if separator in candidate:
            prefix, suffix = candidate.rsplit(separator, 1)
            if title_tokens(prefix) == a and 1 <= len(title_tokens(suffix)) <= 4:
                return True
    return False

def preview(raw, item):
    teaser = n.clean(raw)
    if (titles_match(item["title"], teaser) or
            re.search(r"\b(?:subscribe to (?:continue|read)|sign in to (?:continue|read)|accept (?:all )?cookies|enable javascript)\b", teaser, re.I)):
        return ""
    return n.teaser(teaser, item["title"], item["source"])

def resolve_google(item):
    """Use normal public HTTP redirects or publisher canonical metadata, never private Google calls."""
    url = item["url"]
    expected = urlsplit(item["publisher_url"]).hostname
    for _ in range(3):
        if not url or n.google_news_article(url) != url or not can_fetch(url):
            return None
        status, location, raw = read_once(url, "news.google.com", HEAD_LIMIT, head=True)
        if status in REDIRECTS and location:
            target = urljoin(url, location)
            if allowed(target, expected):
                return target
            if not allowed(target, "news.google.com"):
                return None
            url = n.google_news_article(target)
        elif status == 200:
            md = metadata(raw)
            for target in (md.canonical, md.fields.get("og:url")):
                if target and allowed(target, expected):
                    return target
            return None
        else:
            return None
    return None

def article_preview(item, url, expected):
    if not allowed(url, expected) or not can_fetch(url):
        return ""
    # Check robots before following each same-origin redirect.
    for _ in range(3):
        status, location, raw = read_once(url, expected, HEAD_LIMIT, head=True)
        if status in REDIRECTS:
            url = urljoin(url, location)
            if not allowed(url, expected) or not can_fetch(url):
                return ""
            continue
        if status != 200:
            return ""
        md = metadata(raw)
        titles = (md.fields.get("og:title", ""), md.fields.get("twitter:title", ""), md.title)
        if not any(titles_match(item["title"], t) for t in titles if t):
            return ""
        for key in ("og:description", "description", "twitter:description"):
            result = preview(md.fields.get(key, ""), item)
            if result:
                return result
        return ""
    return ""

def feed_entries(raw):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        return []
    root = ET.fromstring(raw)
    if n.local(root.tag).lower() not in {"rss", "feed", "rdf"}:
        return []
    entries = []
    for e in root.iter():
        if n.local(e.tag) in {"item", "entry"}:
            entries.append((n.clean(n.field(e, "title")), n.field(e, "description", "summary", "content"),
                            n.link(e), n.timestamp(n.field(e, *n.STAMP_KEYS))))
    return entries

def publisher_feeds(origin, expected):
    candidates = [url for name, url in n.PUBLIC_FEEDS
                  if name not in {n.GOOGLE_NEWS_NAME, "Anthropic Newsroom"} and allowed(url, expected)]
    if can_fetch(origin):
        status, raw, final = same_origin_read(origin, expected, HEAD_LIMIT, head=True, obey_robots=True)
        if status == 200:
            candidates.extend(urljoin(final, url) for url in metadata(raw).feeds)
    return list(dict.fromkeys(url for url in candidates if allowed(url, expected)))[:3]

def collect_publisher_feeds(origin, expected):
    entries = []
    try:
        urls = publisher_feeds(origin, expected)
    except Exception:
        return entries
    for url in urls:
        try:
            if not can_fetch(url):
                continue
            status, raw, final = same_origin_read(url, expected, FEED_LIMIT, obey_robots=True)
            if status == 200:
                entries.extend(feed_entries(raw))
        except Exception:
            pass
    return entries

def rss_preview(item, entries, expected):
    dt = n.timestamp(item["published_at"])
    for title, description, link, published in entries:
        if (titles_match(item["title"], title) and allowed(link, expected)
                and published is not None and abs((dt - published).total_seconds()) <= 86400):
            result = preview(description, item)
            if result:
                return result
    return ""

def sitemap_document(raw, expected):
    """Only publisher-advertised, same-origin news sitemap records are candidates."""
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=BytesIO(raw)) as f:
            raw = f.read(FEED_LIMIT + 1)
    if len(raw) > FEED_LIMIT or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        return [], []
    root = ET.fromstring(raw)
    links, indexes = [], []
    kind = n.local(root.tag).lower()
    if kind == "sitemapindex":
        for e in root:
            url = n.field(e, "loc")
            if n.local(e.tag) == "sitemap" and allowed(url, expected):
                indexes.append((url, n.timestamp(n.field(e, "lastmod"))))
    elif kind == "urlset":
        for e in root:
            url = n.field(e, "loc")
            info = next((c for c in e if local_news(c.tag)), None)
            if info is None or not allowed(url, expected):
                continue
            title = n.clean(n.field(info, "title"))
            date = n.timestamp(n.field(info, "publication_date"))
            if title and date:
                links.append((title, url, date))
    return links, indexes

def local_news(tag):
    return tag.startswith("{http://www.google.com/schemas/sitemap-news/0.9}") and n.local(tag) == "news"

def sitemap_priority(url):
    path = urlsplit(url).path.casefold()
    return 0 if re.search(r"(?:news|article)[_./-]", path) else 1

def collect_news_sitemaps(origin, expected):
    rules = robot_rules(urlsplit(origin).hostname)
    if rules in (True, False):
        return []
    seeds = [url for url in (rules.site_maps() or []) if allowed(url, expected)]
    queue = sorted(dict.fromkeys(seeds), key=sitemap_priority)
    visited = set()
    records = []
    # At most four advertised sitemap documents per publisher; no guessed endpoints.
    while queue and len(visited) < 4:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        try:
            status, raw, _ = same_origin_read(url, expected, FEED_LIMIT, obey_robots=True)
            if status != 200:
                continue
            links, nested = sitemap_document(raw, expected)
            records.extend(links)
            # General site indexes may be enormous; follow explicitly news/article
            # child indexes only, preferring their latest dated entries.
            nested = [(u, dt) for u, dt in nested if sitemap_priority(u) == 0 and u not in visited]
            nested.sort(key=lambda row: row[1].timestamp() if row[1] else 0, reverse=True)
            queue = list(dict.fromkeys([u for u, _ in nested[:3]] + queue))
        except Exception:
            pass
    return records

def sitemap_preview(item, records, expected):
    dt = n.timestamp(item["published_at"])
    candidates = [(abs((dt - published).total_seconds()), url)
                  for title, url, published in records
                  if titles_match(item["title"], title) and allowed(url, expected)
                  and abs((dt - published).total_seconds()) <= 86400]
    for _, url in sorted(candidates)[:1]:
        try:
            return article_preview(item, url, expected)
        except Exception:
            pass
    return ""

def test_publisher(items):
    origin = items[0]["publisher_url"]
    expected = urlsplit(origin).hostname
    results = []
    unmatched = []
    for item in items:
        try:
            url = resolve_google(item)
            text = article_preview(item, url, expected) if url else ""
        except Exception:
            url, text = None, ""
        if text:
            results.append(("metadata", item, text))
        else:
            unmatched.append((item, bool(url)))
    entries = collect_publisher_feeds(origin, expected) if unmatched else []
    pending = []
    for item, resolved in unmatched:
        text = rss_preview(item, entries, expected)
        if text:
            results.append(("rss", item, text))
        else:
            pending.append((item, resolved))
    records = collect_news_sitemaps(origin, expected) if pending else []
    for item, resolved in pending:
        text = sitemap_preview(item, records, expected)
        results.append(("sitemap" if text else "resolved_no_preview" if resolved else "unresolved_no_preview", item, text))
    return results

def main():
    snapshot = json.loads((n.ROOT / "news" / "published.json").read_text())
    groups = defaultdict(list)
    for item in snapshot["items"]:
        if (not item.get("excerpt") and item.get("publisher_url")
                and n.item_publisher_url(item) and n.google_news_article(item["url"]) == item["url"]):
            groups[item["publisher_url"]].append(item)
    # Read-only experiment, no deployment, no secrets or article content in logs.
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = [r for group in pool.map(test_publisher, groups.values()) for r in group]
    counts = Counter(method for method, _, _ in results)
    matched = [r for r in results if r[2]]
    print("PREVIEW_PROBE_RESULTS " + json.dumps({
        "articles": len(results), "publishers": len(groups), "metadata": counts["metadata"],
        "rss": counts["rss"], "sitemap": counts["sitemap"], "resolved_no_preview": counts["resolved_no_preview"],
        "unresolved_no_preview": counts["unresolved_no_preview"],
        "preview_total": len(matched), "preview_publishers": len({x[1]["source"] for x in matched}),
        "max_preview_words": max((len(x[2].split()) for x in matched), default=0),
    }, sort_keys=True))
    print("PREVIEW_MATCHED_SOURCES " + json.dumps(dict(sorted(Counter(x[1]["source"] for x in matched).items()))))

if __name__ == "__main__":
    main()
