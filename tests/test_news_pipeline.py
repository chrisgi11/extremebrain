import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import news_pipeline as n
import summarize

NOW = datetime(2026, 12, 28, 20, tzinfo=timezone.utc)

def story(title="AI agents hit critical vulnerability", url="https://www.reuters.com/a", at=NOW-timedelta(hours=1), source="Reuters"):
    return dict(id=url, title=title, url=url, source=source, sources=[source],
                excerpt="A published feed excerpt describing a confirmed issue.", published_at=n.iso(at), category=n.category(title, ""))

class NewsDeskTests(unittest.TestCase):
    def test_alert_atom_and_tracking_removed(self):
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>AI agents and new safeguards</title><published>2026-12-28T19:00:00Z</published>
        <link href="https://www.google.com/url?url=https%3A%2F%2Fwww.reuters.com%2Ftech%2Freport%3Futm_source%3Dfeed"/>
        <content type="html">A report about safeguards for autonomous agents in enterprise tools.</content>
        </entry></feed>'''
        found=n.parse_feed(atom,"Google Alerts",NOW)
        self.assertEqual(len(found),1)
        self.assertEqual(found[0]["url"],"https://www.reuters.com/tech/report")
        self.assertEqual(found[0]["source"],"Reuters")
        self.assertIn("A report about safeguards", found[0]["_evidence"])
        self.assertNotIn("_evidence", n.merge([], found, NOW)[0])

    def test_enterprise_feeds_filter_general_it_and_prioritize_adoption(self):
        rss = b"""<rss><channel>
          <item><title>Retailer deploys AI agents across stores</title><link>https://www.cio.com/article/retail-ai</link><pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><description>Employees will use the tools to improve inventory management and customer service.</description></item>
          <item><title>Windows storage update for IT departments</title><link>https://www.cio.com/article/storage</link><pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><description>New storage settings for enterprise administrators.</description></item>
          <item><title>AI benchmark announcement</title><link>https://www.cio.com/article/benchmark</link><pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><description>Researchers compare models using a new benchmark for reasoning.</description></item>
        </channel></rss>"""
        items = n.parse_feed(rss, "CIO", NOW)
        self.assertEqual(len(items), 2)
        enterprise, generic = items
        self.assertEqual(enterprise["source"], "CIO")
        self.assertTrue(enterprise["enterprise_adoption"])
        self.assertEqual(enterprise["category"], n.CATEGORIES[2])
        self.assertIn("Enterprise AI", n.render_article(enterprise))
        self.assertFalse(generic["enterprise_adoption"])
        self.assertGreater(n.score(enterprise, NOW), n.score(generic, NOW))
        self.assertEqual(n.category("Bank deploys AI agents despite security risks", ""), n.CATEGORIES[1])

    def test_enterprise_alert_metadata_and_rolling_window(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Major retailer expands technology program</title><published>2026-12-28T19:00:00Z</published>
        <link href="https://www.informationweek.com/retailer"/>
        <content type="html">The company is implementing artificial intelligence in customer operations.</content>
        </entry></feed>"""
        items = n.parse_feed(atom, "Google Alerts", NOW)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["category"], n.CATEGORIES[2])
        self.assertTrue(items[0]["enterprise_adoption"])
        self.assertFalse(n.curate(items, NOW+timedelta(hours=24)))
        old = story(title="Bank adopts AI for operations")
        self.assertTrue(n.curate([old], NOW)[0]["enterprise_adoption"])

    def test_old_and_missing_dates_never_republish(self):
        rss=b'''<rss><channel><item><title>Old AI launch</title><link>https://www.reuters.com/old</link><pubDate>Sun, 27 Dec 2026 19:59:00 GMT</pubDate></item></channel></rss>'''
        self.assertEqual(n.parse_feed(rss,"Reuters",NOW),[])
        self.assertFalse(n.fresh(story(at=NOW-timedelta(hours=24)),NOW))
        no_date=b'<rss><channel><item><title>AI</title><link>https://openai.com/test</link></item></channel></rss>'
        with self.assertRaises(ValueError): n.parse_feed(no_date,"OpenAI",NOW)

    def test_merge_corroborates_without_renewing_age(self):
        a=story(at=NOW-timedelta(hours=23))
        b=story(url="https://apnews.com/b",source="Associated Press")
        merged=n.merge([a],[b],NOW)
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]["published_at"],a["published_at"])
        self.assertTrue(n.urgent(merged[0]))
        self.assertFalse(n.urgent(a))
        self.assertEqual(n.curate(merged,NOW+timedelta(hours=2)),[])

    def test_source_and_link_safety(self):
        self.assertIsNone(n.canonical("javascript:alert(1)"))
        self.assertIsNone(n.canonical("https://www.reuters.com.evil.test/fake"))
        self.assertIsNone(n.canonical("https://www.google.com/alerts/feeds/secret/secret"))
        self.assertIsNone(n.canonical("https://example.com/no"))
        self.assertIn("&amp;",n.render_article(story(title="AI <script> & testing")))
        self.assertNotIn("<script>",n.render_article(story(title="AI <script> & testing")))

    def test_xml_and_metadata_safety(self):
        with self.assertRaises(ValueError): n.parse_feed(b'<!DOCTYPE rss><rss/>',"A",NOW)
        self.assertNotIn("bad",n.clean("<script>bad</script><p>Good</p>"))

    def test_publisher_prose_never_persisted_or_rendered(self):
        legacy = story(title="Bank deploys AI for operations")
        legacy["excerpt"] = " ".join(["word"] * 40)
        legacy["summary"] = "Do not publish raw fields."
        legacy["_evidence"] = "Transient evidence."
        merged = n.merge([legacy], [], NOW)
        ranked = n.curate(merged, NOW)
        for article in (merged[0], ranked[0]):
            self.assertTrue(article["enterprise_adoption"])
            self.assertEqual(article["category"], n.CATEGORIES[2])
            for key in ("excerpt", "summary", "description", "content", "_evidence"):
                self.assertNotIn(key, article)
        self.assertNotIn("<p>", n.render_article(legacy))
        self.assertEqual(merged[0]["published_at"], legacy["published_at"])

    def test_source_homepage_and_safe_links(self):
        self.assertEqual(set(n.TRUSTED.values()), set(n.SOURCE_HOME))
        article = story(source="The Verge", url="https://www.theverge.com/story")
        html = n.render_article(article)
        self.assertIn('class="source-link" href="https://www.theverge.com/" target="_blank" rel="noopener noreferrer"', html)
        self.assertEqual(html.count('href="https://www.theverge.com/story"'), 2)
        self.assertEqual(html.count('target="_blank"'), 3)
        self.assertNotIn("source-link", n.render_article(story(source="Unknown")))
        self.assertNotIn(article["excerpt"], html)

    def test_ai_summary_caching_and_fail_open(self):
        article = story()
        evidence = " ".join(f"fact{i}" for i in range(80))
        incoming = [{**article, "_evidence": evidence}]
        text = "The research team announced a new tool that helps administrators identify security problems across deployed systems. According to the report, the software will initially be available to a limited group of customers before a wider release, with the rollout subject to further testing and feedback."
        self.assertTrue(summarize.valid_summary(text, evidence))
        self.assertFalse(summarize.valid_summary("Too short.", evidence))
        self.assertFalse(summarize.valid_summary(" ".join(evidence.split()[:45]), evidence))
        with patch.object(summarize, "request_summaries", return_value={article["id"]: text}) as api:
            self.assertEqual(summarize.enrich([article], incoming, {}, ""), 0)
            api.assert_not_called()
            self.assertEqual(summarize.enrich([article], incoming, {}, "test-key"), 1)
            self.assertEqual(summarize.enrich([article], incoming, {}, "test-key"), 0)
            api.assert_called_once()
        persisted = n.curate(n.merge([article], incoming, NOW), NOW)[0]
        self.assertEqual(persisted["ai_summary"], text)
        self.assertNotIn("_evidence", persisted)
        self.assertIn("Extreme Brain AI summary", n.render_article(persisted))
        self.assertNotIn("Why It Matters", n.render_article(persisted))
        failure = story()
        with patch.object(summarize, "request_summaries", side_effect=TimeoutError):
            self.assertEqual(summarize.enrich([failure], incoming, {}, "test-key"), 0)
        self.assertNotIn("ai_summary", failure)
        self.assertIn("Read More", n.render_article(failure))

    def test_weak_evidence_and_manual_summary_skip_api(self):
        article = story()
        with patch.object(summarize, "request_summaries") as api:
            self.assertEqual(summarize.enrich([article], [{**article, "_evidence":"Too short"}], {}, "test-key"), 0)
            self.assertEqual(summarize.enrich([article], [{**article, "_evidence":"word "*90}], {article["url"]:("manual","credit")}, "test-key"), 0)
            api.assert_not_called()

    def test_editorial_summary_requires_explicit_origin_and_permission(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            path = root/"scripts/editorial-summaries.json"
            url = "https://www.reuters.com/a"
            original = {"url": url, "summary": "Our factual context & perspective.", "kind": "original"}
            with patch.object(n, "ROOT", root):
                self.assertEqual(n.editorial_summaries(), {})
                n.save_json(path, {"items": [original]})
                result = n.editorial_summaries()
                self.assertIn("Extreme Brain summary", n.render_article(story(), editorial=result[url]))
                self.assertIn("context &amp; perspective.", n.render_article(story(), editorial=result[url]))
                self.assertNotIn(story()["excerpt"], n.render_article(story(), editorial=result[url]))
                unauth = {**original, "kind": "authorized", "credit": "Source credit"}
                n.save_json(path, {"items": [unauth]})
                with self.assertRaises(ValueError):
                    n.editorial_summaries()
                auth = {**unauth, "permission": "Written permission reference"}
                n.save_json(path, {"items": [auth]})
                self.assertIn("Source credit", n.render_article(story(), editorial=n.editorial_summaries()[url]))
                self.assertNotIn("Written permission reference", n.render_article(story(), editorial=n.editorial_summaries()[url]))

    def test_render_keeps_branding_and_three_columns(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            (root/"index.html").write_text((n.ROOT/"index.html").read_text())
            (root/"assets").mkdir()
            for f in ["CNAME","favicon.ico","favicon.png","apple-touch-icon.png","assets/brain-in-a-jar.webp", "assets/auto-refresh.js"]:
                (root/f).write_text("test asset")
            with patch.object(n,"ROOT",root), patch.object(n,"SITE",root/"_site"):
                n.render([story()],NOW)
                html=(root/"_site/index.html").read_text()
                self.assertIn("Commentary",html)
                self.assertIn("About Us",html)
                self.assertIn("Copyright &amp; Attribution",html)
                self.assertIn("without advertising or subscriptions",html)
                self.assertNotIn("mailto:",html)
                self.assertNotIn(story()["excerpt"], html)
                self.assertIn("automated summaries are labeled as AI-generated", html)
                self.assertIn("Last 24 Hours",html)
                self.assertIn('target="_blank"',html)
                self.assertEqual(html.count('<section class="column"'),3)
                self.assertEqual(html.count('class="read-more"'),1)
                self.assertTrue((root/"_site/assets/brain-in-a-jar.webp").exists())
                self.assertTrue((root/"_site/assets/auto-refresh.js").exists())
                self.assertIn('src="assets/auto-refresh.js"', html)
                marker = n.load_json(root/"_site/edition.json", {})
                self.assertEqual(marker["edition"], n.iso(NOW))
                self.assertIn(f'datetime="{marker["edition"]}"', html)



class AnthropicNewsroomTests(unittest.TestCase):
    def listing(self):
        return b"""<html><main><p>December 28, 2026</p><ul>
          <li data-listing-row="one"><div><a href="/news/example-release"><h3>New <span>model</span> release</h3></a></div>
          <div><a href="/news/example-release"><p>Anthropic introduces a new model for advanced business and coding tasks.</p></a></div>
          <a href="/news/announcements">Announcements</a><div><time>Dec 28, 2026</time></div>
          <a href="/news/example-release"><h3>New model release</h3></a></li>
          <li data-listing-row="two"><a href="/news/old"><h3>Old release</h3></a><time>Dec 21, 2026</time></li>
          <li data-listing-row="unsafe"><a href="https://example.com/article"><h3>Untrusted</h3></a><time>Dec 28, 2026</time></li>
          <li><a href="/news/navigation"><h3>Not a dated listing row</h3></a><time>Dec 28, 2026</time></li>
          </ul></main></html>"""

    def test_newsroom_listing_extracts_only_official_dated_rows(self):
        rows = n.parse_newsroom_listing(self.listing())
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "New model release")
        self.assertEqual(rows[0]["url"], "https://www.anthropic.com/news/example-release")
        self.assertIn("advanced business", rows[0]["excerpt"])
        with self.assertRaises(ValueError):
            n.parse_newsroom_listing(b"<html><title>Not the newsroom</title></html>")

    def test_official_article_metadata_preferred_and_modified_ignored(self):
        row = n.parse_newsroom_listing(self.listing())[0]
        meta = b"""<meta property="article:published_time" content="2026-12-28T15:30:00Z">
                    <meta property="article:modified_time" content="2026-12-28T19:30:00Z">"""
        item = n.newsroom_item(row, meta, NOW)
        self.assertEqual(item["published_at"], "2026-12-28T15:30:00Z")
        self.assertEqual(item["date_precision"], "time")
        self.assertEqual(item["source"], "Anthropic")
        self.assertIn("advanced business", item["_evidence"])
        self.assertFalse(n.fresh(item, NOW + timedelta(hours=24)))
        old = b"""<meta property="article:published_time" content="2026-12-27T10:00:00Z">
                   <meta property="article:modified_time" content="2026-12-28T19:55:00Z">"""
        self.assertIsNone(n.newsroom_item(row, old, NOW))

    def test_date_only_is_conservative_not_false_timestamp(self):
        rows = n.parse_newsroom_listing(self.listing())
        item = n.newsroom_item(rows[0], None, NOW)
        self.assertEqual(item["date_precision"], "date")
        self.assertEqual(item["published_at"], "2026-12-28T00:00:00Z")
        self.assertEqual(n.display_date(item["published_at"], "date"), "Dec. 28, 2026")
        self.assertIsNone(n.newsroom_item(rows[1], None, NOW))
        self.assertIsNone(n.newsroom_item(rows[0], None, NOW + timedelta(days=1)))

    def test_fetch_only_requests_fresh_candidates(self):
        requests = []
        def fake(url):
            requests.append(url)
            if url == n.ANTHROPIC_NEWSROOM:
                return self.listing()
            return b'<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-12-28T15:30:00Z"}</script>'
        with patch.object(n,"read_anthropic_page",fake):
            name, items, error = n.fetch(("Anthropic Newsroom", n.ANTHROPIC_NEWSROOM), NOW)
        self.assertEqual(name,"Anthropic Newsroom")
        self.assertIsNone(error)
        self.assertEqual(len(items),1)
        self.assertEqual(requests,[n.ANTHROPIC_NEWSROOM,"https://www.anthropic.com/news/example-release"])

if __name__=="__main__": unittest.main()

