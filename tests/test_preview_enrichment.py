from pathlib import Path
import gzip
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import preview_enrichment as p

ITEM = {"title": "Bank adopts AI tools for operations", "source": "examplepress.com",
        "url": "https://news.google.com/rss/articles/CBMiABC",
        "publisher_url": "https://examplepress.com/", "published_at": "2026-12-28T19:00:00Z"}
PREVIEW = "The bank announced a new technology program to support internal operations and improve customer service."

class PreviewEnrichmentTests(unittest.TestCase):
    def test_allowed_https_publisher_only(self):
        self.assertTrue(p.allowed("https://www.examplepress.com/story", "examplepress.com"))
        for value in ("http://examplepress.com/", "https://examplepress.com.other.com/", "https://user@examplepress.com/", "https://examplepress.com:8080/", "https://127.0.0.1/", "https://examplepress.com/a\\b"):
            self.assertFalse(p.allowed(value, "examplepress.com"))
        for value in ("https://wired.com/a", "https://news.theverge.com/a"):
            self.assertFalse(p.allowed(value, p.urlsplit(value).hostname))
        for ip in ("127.0.0.1", "10.0.0.1", "192.168.1.10", "169.254.169.254", "::1", "ff02::1", "::ffff:8.8.8.8"):
            self.assertFalse(p.public_ip(ip))
        self.assertTrue(p.public_ip("8.8.8.8"))

    def test_groups_only_valid_google_news_publishers(self):
        self.assertEqual(p.candidate_groups([ITEM]), {ITEM["publisher_url"]: [ITEM]})
        for bad in ({**ITEM, "source": "Wrong Publisher"}, {**ITEM, "publisher_url": "https://wired.com/"},
                    {**ITEM, "url": "https://examplepress.com/story"}, {**ITEM, "excerpt": PREVIEW}):
            self.assertEqual(p.candidate_groups([bad]), {})

    def test_publisher_tries_rss_first_and_sitemaps_only_for_missing_previews(self):
        second = {**ITEM, "title": "Another story on artificial intelligence"}
        with patch.object(p, "collect_publisher_feeds", return_value=[]), patch.object(p, "rss_preview", side_effect=[PREVIEW, ""]), patch.object(p, "collect_news_sitemaps", return_value=[]), patch.object(p, "sitemap_preview", return_value=PREVIEW) as sitemap:
            result = p.enrich_publisher([ITEM, second])
            self.assertEqual([method for method, _, _ in result], ["rss", "sitemap"])
            sitemap.assert_called_once_with(second, [], "examplepress.com")

    def test_metadata_requires_matching_title_and_no_boilerplate(self):
        html = ('<html><head><meta property="og:title" content="' + ITEM["title"] + '"><meta name="description" content="' + PREVIEW + '"></head><body>Ignored body</body>').encode()
        with patch.object(p, "can_fetch", return_value=True), patch.object(p, "read_once", return_value=(200, "", html)):
            self.assertEqual(p.article_preview(ITEM, "https://examplepress.com/story", "examplepress.com"), PREVIEW)
        with patch.object(p, "can_fetch", return_value=True), patch.object(p, "read_once", return_value=(200, "", html.replace(ITEM["title"].encode(), b"An unrelated story"))):
            self.assertEqual(p.article_preview(ITEM, "https://examplepress.com/story", "examplepress.com"), "")
        self.assertEqual(p.preview("Subscribe to continue reading our great coverage", ITEM), "")
        self.assertEqual(len(p.preview(" ".join(["word"] * 45), ITEM).split()), 22)

    def test_rss_match_requires_same_publisher_direction_title_and_date(self):
        rss = ('<rss><channel><item><title>' + ITEM["title"] + '</title><description>' + PREVIEW + '</description><link>https://examplepress.com/story</link><pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate></item></channel></rss>').encode()
        entries = p.feed_entries(rss)
        self.assertEqual(p.rss_preview(ITEM, entries, "examplepress.com"), PREVIEW)
        self.assertEqual(p.rss_preview(ITEM, entries, "otherpress.com"), "")
        self.assertEqual(p.rss_preview({**ITEM, "published_at": "2026-12-25T19:00:00Z"}, entries, "examplepress.com"), "")
        self.assertEqual(p.rss_preview({**ITEM, "title": "Bank does not adopt AI tools"}, entries, "examplepress.com"), "")

    def test_html_metadata_does_not_parse_article_body(self):
        md = p.metadata(b'<head><title>Article Title</title><link rel="alternate" type="application/rss+xml" href="/feed/"></head><body><meta name="description" content="Ignore"/></body>')
        self.assertEqual(md.feeds, ["/feed/"])
        self.assertEqual(md.title, "Article Title")
        self.assertNotIn("description", md.fields)

    def test_nul_bytes_rejected_before_parsing_preview_xml(self):
        for raw in ("<rss/>".encode("utf-16"), b"<rss/>\x00", b"<rss>\x00</rss>"):
            with self.subTest(raw=raw), patch.object(p.ET, "fromstring") as parser:
                self.assertEqual(p.feed_entries(raw), [])
                parser.assert_not_called()
        for raw in ("<urlset/>".encode("utf-16"), b"<urlset/>\x00",
                    gzip.compress(b"<urlset/>\x00")):
            with self.subTest(raw=raw), patch.object(p.ET, "fromstring") as parser:
                self.assertEqual(p.sitemap_document(raw, "examplepress.com"), ([], []))
                parser.assert_not_called()

    def test_news_sitemap_matches_title_date_and_origin(self):
        source = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"><url><loc>https://examplepress.com/story</loc><news:news><news:publication_date>2026-12-28T19:00:00Z</news:publication_date><news:title>' + ITEM["title"] + '</news:title></news:news></url><url><loc>https://wired.com/story</loc><news:news><news:publication_date>2026-12-28T19:00:00Z</news:publication_date><news:title>' + ITEM["title"] + '</news:title></news:news></url></urlset>'
        records, indexes = p.sitemap_document(source.encode(), "examplepress.com")
        self.assertEqual(len(records), 1)
        self.assertEqual(indexes, [])
        with patch.object(p, "article_preview", return_value=PREVIEW) as fetch:
            self.assertEqual(p.sitemap_preview(ITEM, records, "examplepress.com"), PREVIEW)
            fetch.assert_called_once_with(ITEM, "https://examplepress.com/story", "examplepress.com")
        with patch.object(p, "article_preview") as fetch:
            self.assertEqual(p.sitemap_preview({**ITEM, "title": "Unrelated title"}, records, "examplepress.com"), "")
            fetch.assert_not_called()

    def test_sitemap_index_uses_only_same_origin_and_news_paths(self):
        source = b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://examplepress.com/news-sitemap.xml</loc></sitemap><sitemap><loc>https://otherpress.com/news-sitemap.xml</loc></sitemap></sitemapindex>'
        records, indexes = p.sitemap_document(source, "examplepress.com")
        self.assertEqual(records, [])
        self.assertEqual(indexes, [("https://examplepress.com/news-sitemap.xml", None)])
        self.assertEqual(p.sitemap_priority(indexes[0][0]), 0)
        self.assertEqual(p.sitemap_document(b'<!DOCTYPE x><urlset/>', "examplepress.com"), ([], []))

    def test_redirect_cannot_bypass_robots(self):
        with patch.object(p, "can_fetch", side_effect=[True, False]), patch.object(p, "read_once", return_value=(302, "/blocked", b"")) as fetch:
            status, _, _ = p.same_origin_read("https://examplepress.com/", "examplepress.com", 100, obey_robots=True)
            self.assertEqual(status, 0)
            self.assertEqual(fetch.call_count, 1)

if __name__ == "__main__":
    unittest.main()
