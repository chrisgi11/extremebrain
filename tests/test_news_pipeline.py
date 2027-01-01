import sys
from html import unescape
import json
import re
import subprocess
from contextlib import redirect_stdout
from io import StringIO
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import news_pipeline as n

NOW = datetime(2026, 12, 28, 20, tzinfo=timezone.utc)

def story(title="AI agents hit critical vulnerability", url="https://www.reuters.com/a", at=NOW-timedelta(hours=1), source="Reuters"):
    return dict(id=url, title=title, url=url, source=source, sources=[source],
                excerpt="A published feed excerpt describing a confirmed issue.", published_at=n.iso(at), category=n.category(title, ""))

class NewsDeskTests(unittest.TestCase):
    def test_story_read_more_and_email_share(self):
        article = story(title="AI & Gemini: what's next? — 2027", url="https://www.reuters.com/story?a=1&b=2")
        archive, codes = n.reserve_share_links([article], {})
        code = codes[article["url"]]
        html = n.render_article(article, share_code=code)
        self.assertIn('class="read-more" href="https://www.reuters.com/story?a=1&amp;b=2"', html)
        self.assertIn(article["excerpt"], html)
        href = unescape(re.search(r'class="share-link" href="([^"]+)"', html).group(1))
        parsed = urlsplit(href)
        self.assertEqual(parsed.scheme, "mailto")
        self.assertEqual(parsed.path, "")
        self.assertEqual(parse_qs(parsed.query), {
            "subject": ["Article from ExtremeBrain"],
            "body": [article["title"] + " (" + article["source"] + ")\r\n\r\n" + n.SHARE_BASE + code + "/"],
        })
        self.assertEqual(archive[code], article["url"])

    def test_static_fallback_edition_has_no_email_share(self):
        html = (n.ROOT / "index.html").read_text()
        articles = re.findall(r'<article class="story[^"]*">.*?</article>', html, re.S)
        self.assertTrue(articles)
        for article in articles:
            self.assertEqual(article.count('class="read-more"'), 1)
        self.assertNotIn('class="share-link"', html)
        self.assertNotIn('mailto:', html)

    def test_short_link_stability_collision_and_destination_validation(self):
        item = story(url="https://www.reuters.com/story?a=1&b=2")
        archive, codes = n.reserve_share_links([item], {})
        code = codes[item["url"]]
        self.assertEqual(len(code), 10)
        self.assertEqual(n.reserve_share_links([item], archive), (archive, codes))
        existing = {code: "https://www.reuters.com/previous"}
        extended, extended_codes = n.reserve_share_links([item], existing)
        self.assertEqual(extended[code], existing[code])
        self.assertEqual(extended_codes[item["url"]], code + n.sha256(item["url"].encode()).hexdigest()[10:12])
        for invalid in ["javascript:alert(1)", "https://127.0.0.1/a", "https://evil.com@reuters.com/a",
                        "https://extremebrain.com/s/anything/", "https://www.wired.com/a"]:
            self.assertEqual(n.reserve_share_links([story(url=invalid)], {}), ({}, {}))
        with self.assertRaises(ValueError):
            n.reserve_share_links([], {"../../path": item["url"]})

    def test_google_news_short_link_keeps_published_article_destination(self):
        item = self.google_story()
        archive, codes = n.reserve_share_links([item], {})
        self.assertEqual(archive[codes[item["url"]]], item["url"])
        self.assertNotEqual(archive[codes[item["url"]]], item["publisher_url"])

    def google_story(self, key="one", **kwargs):
        item = story(title="Company deploys AI agents", url=f"https://news.google.com/rss/articles/{key}")
        item.update(excerpt="", publisher_url="https://www.reuters.com/")
        item.update(kwargs)
        return item

    def test_preview_enrichment_keeps_fresh_story_order_and_updates_state(self):
        direct = story(url="https://reuters.com/direct")
        google = self.google_story()
        missing = self.google_story("two")
        ranked = [google.copy(), direct.copy(), missing.copy()]
        merged = [article.copy() for article in ranked]
        attempts = {}
        teaser = " ".join(["preview"] * 36)
        lines = [json.dumps({"id": google["id"], "method": "rss", "excerpt": teaser}),
                 json.dumps({"id": direct["id"], "method": "rss", "excerpt": "Do not replace an existing publisher preview."}),
                 json.dumps({"id": missing["id"], "method": "unknown", "excerpt": "Do not accept unrecognized enrichment methods."}),
                 "malformed json"]
        result = subprocess.CompletedProcess([], 0, "\n".join(lines).encode(), b"")
        out = StringIO()
        with patch.object(n.subprocess, "run", return_value=result) as run, redirect_stdout(out):
            n.enrich_previews(ranked, merged, attempts, NOW)
        self.assertEqual([a["id"] for a in ranked], [google["id"], direct["id"], missing["id"]])
        self.assertEqual(len(ranked[0]["excerpt"].split()), 22)
        self.assertEqual(merged[0]["excerpt"], ranked[0]["excerpt"])
        self.assertEqual(ranked[1], direct)
        self.assertEqual(ranked[2], missing)
        self.assertEqual(n.trim_preview_attempts(attempts, merged), {missing["id"]: n.iso(NOW)})
        self.assertIn("attempted=2, restored=1, rss=1, sitemap=0", out.getvalue())
        self.assertNotIn(teaser, out.getvalue())
        self.assertEqual(run.call_args.kwargs["timeout"], n.PREVIEW_LOOKUP_TIMEOUT)
        self.assertNotIn("GOOGLE_ALERTS_FEED", run.call_args.kwargs["env"])
        self.assertNotIn("GITHUB_TOKEN", run.call_args.kwargs["env"])

    def test_preview_timeout_preserves_completed_results_and_missing_stories(self):
        a, b = self.google_story(), self.google_story("two")
        ranked, merged = [a.copy(), b.copy()], [a.copy(), b.copy()]
        preview = "A verified public publisher description about the current AI rollout."
        partial = (json.dumps({"id": a["id"], "method": "sitemap", "excerpt": preview}) + '\n{"id":').encode()
        error = subprocess.TimeoutExpired("preview worker", n.PREVIEW_LOOKUP_TIMEOUT, output=partial)
        attempts = {}
        with patch.object(n.subprocess, "run", side_effect=error):
            n.enrich_previews(ranked, merged, attempts, NOW)
        self.assertEqual(ranked[0]["excerpt"], preview)
        self.assertEqual(ranked[1]["excerpt"], "")
        self.assertEqual(len(merged), 2)
        self.assertEqual(attempts[b["id"]], n.iso(NOW))

    def test_preview_lookup_backoff_and_exclusions(self):
        fresh, retry = self.google_story(), self.google_story("two")
        blocked = self.google_story("blocked", publisher_url="https://www.wired.com/", source="WIRED")
        stale = self.google_story("old", published_at=n.iso(NOW-timedelta(hours=24)))
        already = self.google_story("has-preview", excerpt="Existing public publisher source preview.")
        attempts = {fresh["id"]: n.iso(NOW-timedelta(minutes=15)), retry["id"]: n.iso(NOW-timedelta(hours=4))}
        self.assertEqual(n.preview_candidates([fresh, retry, blocked, stale, already, story()], attempts, NOW), [retry])
        self.assertEqual(n.trim_preview_attempts({fresh["id"]: "invalid", "gone": n.iso(NOW)}, [fresh]), {})

    def test_missing_preview_worker_never_raises_or_drops_story(self):
        google = self.google_story()
        ranked, merged, attempts = [google.copy()], [google.copy()], {}
        with patch.object(n.subprocess, "run", side_effect=OSError("unavailable")):
            n.enrich_previews(ranked, merged, attempts, NOW)
        self.assertEqual(ranked, [google])
        self.assertEqual(merged, [google])
        self.assertEqual(attempts, {google["id"]: n.iso(NOW)})

    def test_preview_worker_runs_only_when_publication_is_due(self):
        article = self.google_story(published_at=n.iso(datetime.now(timezone.utc)-timedelta(minutes=5)))
        with TemporaryDirectory() as td:
            root = Path(td)
            state = root / "news/state.json"
            snapshot = root / "news/published.json"
            def fake_fetch(spec, now):
                return spec[0], [article] if spec[0] == "Google News" else [], None
            with patch.object(n, "ROOT", root), patch.object(n, "STATE", state), patch.object(n, "SNAPSHOT", snapshot), patch.object(n, "fetch", side_effect=fake_fetch), patch.object(n, "enrich_previews") as enrich, patch.object(n, "render") as render, patch.dict(n.os.environ, {"GOOGLE_ALERTS_FEED": n.GOOGLE_NEWS_FEED}, clear=True), redirect_stdout(StringIO()):
                with patch.object(sys, "argv", ["news_pipeline.py", "--mode", "collect"]):
                    n.main()
                enrich.assert_not_called()
                render.assert_not_called()
                with patch.object(sys, "argv", ["news_pipeline.py", "--mode", "force"]):
                    n.main()
                enrich.assert_called_once()
                render.assert_called_once()
                self.assertEqual(len(n.load_json(root / "news/next-published.json", {})["items"]), 1)


    def test_secret_can_override_google_news_search_without_duplicate_feed(self):
        new_url = "https://news.google.com/rss/search?q=enterprise%20AI&hl=en-US&gl=US&ceid=US%3Aen"
        configured = n.configured_feeds(new_url)
        self.assertEqual(len(configured), len(n.PUBLIC_FEEDS))
        self.assertEqual([url for name, url in configured if name == "Google News"], [new_url])
        self.assertNotIn(("Google News", n.GOOGLE_NEWS_FEED), configured)
        self.assertEqual(dict(configured)["CIO"], dict(n.PUBLIC_FEEDS)["CIO"])
        self.assertNotIn("Google Alerts", dict(configured))
        self.assertEqual(n.configured_feeds(n.GOOGLE_NEWS_FEED), list(n.PUBLIC_FEEDS))

    def test_legacy_alerts_secret_and_public_defaults_still_supported(self):
        self.assertEqual(n.configured_feeds(""), list(n.PUBLIC_FEEDS))
        alert = "https://www.google.com/alerts/feeds/test-id/test-feed"
        configured = n.configured_feeds(alert)
        self.assertEqual(configured, [("Google Alerts", alert), *n.PUBLIC_FEEDS])

    def test_deepmind_direct_feed_removed_but_publisher_remains_eligible(self):
        self.assertNotIn("Google DeepMind", dict(n.configured_feeds("")))
        url = "https://deepmind.google/blog/example/"
        self.assertEqual(n.canonical(url), url)
        self.assertEqual(n.publisher(url), "Google DeepMind")

    def test_invalid_secret_errors_never_disclose_value(self):
        for bad in ("http://news.google.com/rss/search?q=private",
                    "https://news.google.com.evil.com/rss/search?q=private",
                    "https://news.google.com/rss/search?q=",
                    "https://news.google.com/rss/search?q=private&q=duplicate",
                    "https://user:pass@news.google.com/rss/search?q=private",
                    "https://news.google.com/rss/articles/private",
                    "https://news.google.com:8080/rss/search?q=private",
                    "https://www.google.com/alerts/feeds/",
                    "https://[malformed/private"):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as exc:
                n.configured_feeds(bad)
            self.assertNotIn("private", str(exc.exception))
            self.assertNotIn(bad, str(exc.exception))

    def test_google_news_feed_configuration(self):
        query = parse_qs(urlsplit(dict(n.PUBLIC_FEEDS)["Google News"]).query)
        self.assertEqual(query["q"], ['AI OR "artificial intelligence" OR "rogue agent" OR "enterprise AI" OR "corporate AI" OR ChatGPT OR Claude OR Gemini'])
        self.assertEqual(query["hl"], ["en-US"])
        self.assertEqual(query["gl"], ["US"])
        self.assertEqual(query["ceid"], ["US:en"])

    def test_google_news_rss_links_and_publisher_metadata(self):
        rss = b'''<rss><channel>
          <item><title>Company adopts AI agents - Reuters</title><link>https://news.google.com/rss/articles/CBMiABC_123?oc=5</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><source url="https://www.reuters.com">Reuters</source>
          <description>&lt;a&gt;Company adopts AI agents&lt;/a&gt; &lt;font&gt;Reuters&lt;/font&gt;</description></item>
          <item><title>Gemini update - Example Press</title><link>https://news.google.com/rss/articles/CBMiDEF</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><source url="https://news.examplepress.com/">Example Press</source></item>
          <item><title>Claude product news</title><link>https://news.examplepress.com/claude</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate><source url="https://news.examplepress.com/">Example Press</source></item>
        </channel></rss>'''
        items = n.parse_feed(rss, "Google News", NOW)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["title"], "Company adopts AI agents")
        self.assertEqual(items[0]["source"], "Reuters")
        self.assertEqual(items[0]["publisher_url"], "https://www.reuters.com/")
        self.assertEqual(items[0]["url"], "https://news.google.com/rss/articles/CBMiABC_123")
        self.assertEqual(items[0]["excerpt"], "")
        self.assertEqual(items[1]["source"], "news.examplepress.com")
        self.assertEqual(items[2]["url"], "https://news.examplepress.com/claude")
        self.assertNotIn("publisher_url", items[2])
        ranked = n.curate(n.merge([], items, NOW), NOW)
        self.assertEqual(len(ranked), 3)
        for item in ranked:
            self.assertTrue(n.fresh(item, NOW))
            self.assertIn('href="' + n.source_home(item) + '"', n.render_article(item))
            self.assertEqual(n.render_article(item).count('href="' + item["url"] + '"'), 2)
        self.assertEqual(n.merge(items, [], NOW + timedelta(hours=24)), [])
        # Only the explicit Google News feed gets this exception.
        self.assertEqual(len(n.parse_feed(rss, "Google Alerts", NOW)), 1)
        duplicate = story(title=items[0]["title"], url="https://www.reuters.com/ai/agents")
        self.assertEqual(len(n.merge(items, [duplicate], NOW)), 3)

    def test_google_news_rejects_excluded_missing_and_unsafe_sources(self):
        entries = [
            ('https://news.google.com/rss/articles/one', '<source url="https://news.wired.com">WIRED</source>'),
            ('https://news.google.com/rss/articles/two', '<source url="https://www.theverge.com">The Verge</source>'),
            ('https://news.google.com/rss/articles/three', ''),
            ('https://news.google.com/rss/articles/four', '<source url="http://127.0.0.1/">Private</source>'),
            ('https://news.google.com/rss/articles/five', '<source url="https://news.google.com/">Google News</source>'),
            ('https://news.google.com/redirect', '<source url="https://reuters.com">Reuters</source>'),
            ('https://news.google.com/rss/articles/six/extra', '<source url="https://reuters.com">Reuters</source>'),
            ('https://news.google.com/rss/articles/seven', '<source url="https://www.google.com/url?q=https%3A%2F%2Freuters.com">Reuters</source>'),
            ('https://www.wired.com/article', '<source url="https://reuters.com">Reuters</source>'),
        ]
        rss = '<rss><channel>' + ''.join(f'<item><title>AI story</title><link>{url}</link><pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>{source}</item>' for url, source in entries) + '</channel></rss>'
        log = StringIO()
        with redirect_stdout(log):
            self.assertEqual(n.parse_feed(rss.encode(), "Google News", NOW), [])
        self.assertIn("excluded_publisher=3", log.getvalue())
        self.assertIn("accepted=0", log.getvalue())
        article = story(url="https://news.google.com/rss/articles/one")
        self.assertFalse(n.fresh(article, NOW))
        for origin in ("https://theverge.com/", "https://sub.wired.com/", "https://news.google.com/", "https://www.reuters.com/path"):
            article["publisher_url"] = origin
            self.assertFalse(n.fresh(article, NOW))
        article["publisher_url"] = "https://www.reuters.com/"
        self.assertTrue(n.fresh(article, NOW))
        article["source"] = "Fox News"
        self.assertFalse(n.fresh(article, NOW))
        self.assertEqual(n.merge([article], [], NOW), [])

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
        self.assertIn("A report about safeguards", found[0]["excerpt"])
        self.assertLessEqual(len(found[0]["excerpt"].split()), 22)

    def test_alert_diagnostics_account_for_rejections_without_disclosing_content(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>AI update</title><published>2026-12-28T19:00:00Z</published><link href="https://www.reuters.com/accepted"/></entry>
          <entry><title>Old AI update</title><published>2026-12-27T19:00:00Z</published><link href="https://www.reuters.com/old"/></entry>
          <entry><title>Future AI update</title><published>2026-12-28T21:00:00Z</published><link href="https://www.reuters.com/future"/></entry>
          <entry><title>Missing date AI update</title><link href="https://www.reuters.com/missing"/></entry>
          <entry><title>AI rejected source</title><published>2026-12-28T19:00:00Z</published><link href="https://www.wired.com/story"/></entry>
          <entry><title></title><published>2026-12-28T19:00:00Z</published><link href="https://www.reuters.com/empty"/></entry>
          <entry><title>Sports game result</title><published>2026-12-28T19:00:00Z</published><link href="https://www.reuters.com/off-topic"/></entry>
        </feed>"""
        out = StringIO()
        with redirect_stdout(out):
            items = n.parse_feed(atom, "Google Alerts", NOW)
        self.assertEqual(len(items), 1)
        log = out.getvalue()
        for count in ("total=7", "accepted=1", "missing_or_invalid_date=1",
                      "too_old=1", "future_date=1", "excluded_publisher=1",
                      "invalid_title=1", "off_topic=1"):
            self.assertIn(count, log)
        self.assertNotIn("https://", log)
        self.assertNotIn("AI update", log)
        with redirect_stdout(out):
            self.assertEqual(n.parse_feed(b'<feed xmlns="http://www.w3.org/2005/Atom"/>', "Google Alerts", NOW), [])
        self.assertIn("total=0, accepted=0", out.getvalue())

    def test_google_alerts_open_publisher_policy(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>ChatGPT sends hiker toward cliff</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://www.google.com/url?url=https%3A%2F%2Fwww.foxnews.com%2Fus%2Fhiker%3Futm_source%3Drss"/></entry>
          <entry><title>AI research in a new field</title><published>2026-12-28T18:00:00Z</published>
          <link href="https://www.examplepress.com/tech/report"/></entry>
          <entry><title>Basketball results</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://www.examplepress.com/sports"/></entry>
          <entry><title>AI commentary</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://news.theverge.com/a"/></entry>
          <entry><title>AI product update</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://www.google.com/url?q=https%3A%2F%2Fwww.wired.com%2Fstory"/></entry>
        </feed>"""
        log = StringIO()
        with redirect_stdout(log):
            found = n.parse_feed(atom, "Google Alerts", NOW)
        self.assertEqual([x["source"] for x in found], ["Fox News", "examplepress.com"])
        self.assertEqual(found[0]["url"], "https://www.foxnews.com/us/hiker")
        self.assertIn("https://www.foxnews.com/", n.render_article(found[0]))
        self.assertIn('href="https://www.examplepress.com/"', n.render_article(found[1]))
        self.assertIn("excluded_publisher=2", log.getvalue())
        self.assertEqual(len(n.curate(n.merge([], found, NOW), NOW)), 2)
        self.assertEqual(n.merge(found, [], NOW + timedelta(hours=25)), [])

    def test_public_url_safety_and_unresolved_google_links(self):
        for bad in ("https://127.0.0.1/private", "https://[::1]/", "http://localhost/",
                    "https://a.local/", "https://router.internal/", "https://x.invalid/",
                    "https://user:pass@www.examplepress.com/", "https://examplepress.com:8080/",
                    "https://www.examplepress.com/a\\b", "https://bad..examplepress.com/",
                    "https://news.google.com/rss/articles/opaque", "https://www.google.com/alerts/feeds/secret"):
            self.assertIsNone(n.canonical(bad), bad)
        self.assertEqual(n.canonical_result("https://news.google.com/rss/articles/opaque")[1], "unresolved_google_link")
        self.assertEqual(n.canonical_result("https://wired.com./story")[1], "excluded_publisher")
        self.assertEqual(n.canonical("https://www.examplepress.com/story"), "https://www.examplepress.com/story")

    def test_unfamiliar_publishers_do_not_manufacture_priority(self):
        a = story(url="https://news.examplepress.com/a", source="news.examplepress.com")
        b = story(url="https://another.examplepress.com/b", source="another.examplepress.com")
        a["sources"].extend(["The Verge", "WIRED", "wired.com", "theverge.com"])
        result = n.merge([a], [b], NOW)
        self.assertEqual(len(result), 1)
        self.assertEqual(set(result[0]["sources"]), {a["source"], b["source"]})
        self.assertFalse(n.urgent(result[0]))
        self.assertEqual(n.curate(result, NOW)[0]["sources"], result[0]["sources"])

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
        self.assertEqual(n.canonical("https://example.com/no"), "https://example.com/no")
        self.assertIn("&amp;",n.render_article(story(title="AI <script> & testing")))
        self.assertNotIn("<script>",n.render_article(story(title="AI <script> & testing")))

    def test_xml_and_metadata_safety(self):
        with self.assertRaises(ValueError): n.parse_feed(b'<!DOCTYPE rss><rss/>',"A",NOW)
        self.assertNotIn("bad",n.clean("<script>bad</script><p>Good</p>"))

    def test_feed_encoding_diagnostics_and_clean_utf8(self):
        rss = ("<rss><channel><item><title>AI café expansion</title>"
               "<link>https://example.com/story</link>"
               "<pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>"
               "</item></channel></rss>")
        for prefix, expected in (
            (b"", "UTF-8 (XML default)"),
            (b"\xef\xbb\xbf", "UTF-8 (BOM)"),
            (b'<?xml version="1.0" encoding="UTF-8"?>', "UTF-8 (XML declaration)"),
        ):
            with self.subTest(expected=expected), redirect_stdout(StringIO()) as output:
                result = n.parse_feed(prefix + rss.encode("utf-8"), "Test feed", NOW)
                self.assertEqual(result[0]["title"], "AI café expansion")
                self.assertIn(f"Test feed feed encoding: {expected}, nul_bytes=0", output.getvalue())
                self.assertNotIn("example.com", output.getvalue())
        raw = b'<?xml version="1.0" encoding="ISO-8859-1"?>' + rss.encode("latin-1")
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(n.parse_feed(raw, "Test feed", NOW)[0]["title"], "AI café expansion")
            self.assertIn("ISO8859-1 (XML declaration), nul_bytes=0", output.getvalue())

    def test_feed_rejects_every_nul_before_xml_parser(self):
        xml = '<?xml version="1.0"?><rss/>'
        for raw, signal in (
            (b"\xff\xfe" + xml.encode("utf-16-le"), "UTF-16LE (BOM)"),
            (b"\xfe\xff" + xml.encode("utf-16-be"), "UTF-16BE (BOM)"),
            (xml.encode("utf-16-le"), "UTF-16LE (byte pattern)"),
            (xml.encode("utf-16-be"), "UTF-16BE (byte pattern)"),
            (b"\xff\xfe\x00\x00" + xml.encode("utf-32-le"), "UTF-32LE (BOM)"),
            (b"\x00\x00\xfe\xff" + xml.encode("utf-32-be"), "UTF-32BE (BOM)"),
            (xml.encode("utf-32-le"), "UTF-32LE (byte pattern)"),
            (xml.encode("utf-32-be"), "UTF-32BE (byte pattern)"),
            (b"\x00<rss/>", "unknown (NUL bytes present)"),
            (b"<rss>\x00</rss>", "unknown (NUL bytes present)"),
            (b"<rss/>\x00", "unknown (NUL bytes present)"),
        ):
            with self.subTest(signal=signal), patch.object(n.ET, "fromstring") as parser, redirect_stdout(StringIO()) as output:
                with self.assertRaises(n.NullByteFeedError):
                    n.parse_feed(raw, "Test feed", NOW)
                parser.assert_not_called()
                self.assertIn(f"{signal}, nul_bytes={raw.count(bytes([0]))}", output.getvalue())

    def test_fetch_reports_nul_rejection_as_nonblocking_source_error(self):
        with patch.object(n, "urlopen") as request, redirect_stdout(StringIO()) as output:
            request.return_value.__enter__.return_value.read.return_value = b"<rss/>\x00"
            self.assertEqual(n.fetch(("Test feed", "https://example.com/feed"), NOW),
                             ("Test feed", [], "NullByteFeedError"))
            self.assertIn("nul_bytes=1", output.getvalue())
            self.assertNotIn("example.com", output.getvalue())

    def test_public_source_previews_bounded_and_restored(self):
        legacy = story(title="Bank deploys AI for operations")
        legacy["excerpt"] = " ".join(["word"] * 40)
        legacy["summary"] = "Do not publish this raw field."
        legacy["description"] = "Also not for publication."
        merged = n.merge([legacy], [], NOW)
        ranked = n.curate(merged, NOW)
        for article in (merged[0], ranked[0]):
            self.assertTrue(article["enterprise_adoption"])
            self.assertEqual(article["category"], n.CATEGORIES[2])
            self.assertEqual(len(article["excerpt"].split()), 22)
            self.assertTrue(article["excerpt"].endswith("…"))
            for key in ("summary", "description", "content"):
                self.assertNotIn(key, article)
            self.assertEqual(article["published_at"], legacy["published_at"])
        self.assertIn(ranked[0]["excerpt"], n.render_article(legacy))
        self.assertNotIn(legacy["excerpt"], n.render_article(legacy))
        cached = story(title="Bank deploys AI for operations")
        cached.pop("excerpt")
        rehydrated = n.merge([cached], [legacy], NOW)
        self.assertEqual(rehydrated[0]["excerpt"], ranked[0]["excerpt"])
        self.assertNotIn("<p>", n.render_article(cached))

    def test_teaser_safety_and_source_attribution(self):
        self.assertEqual(n.teaser(" ".join(["word"] * 40), "Title", "Source").count("word"), 22)
        self.assertEqual(n.teaser("Title Source", "Title", "Source"), "")
        article = story()
        article["excerpt"] = "A short source preview about <script> & careful extraction."
        html = n.render_article(article)
        self.assertIn("&lt;script&gt; &amp;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("Reuters", html)
        self.assertIn('target="_blank"', html)

    def test_source_homepage_and_safe_links(self):
        self.assertEqual(set(n.TRUSTED.values()), set(n.SOURCE_HOME))
        article = story(source="TechCrunch", url="https://techcrunch.com/story")
        html = n.render_article(article)
        self.assertIn('class="source-link" href="https://techcrunch.com/" target="_blank" rel="noopener noreferrer"', html)
        self.assertEqual(html.count('href="https://techcrunch.com/story"'), 2)
        self.assertEqual(html.count('target="_blank"'), 3)
        self.assertNotIn("source-link", n.render_article(story(source="Unknown")))
        self.assertIn(article["excerpt"], html)

    def test_excluded_paywalled_source_cannot_reappear(self):
        self.assertNotIn("The Verge", dict(n.PUBLIC_FEEDS))
        self.assertNotIn("The Verge", n.TRUSTED.values())
        self.assertNotIn("The Verge", n.SOURCE_HOME)
        blocked = story(source="The Verge", url="https://www.theverge.com/story")
        allowed = story(url="https://www.reuters.com/tech/story")
        allowed["sources"].append("The Verge")
        self.assertIsNone(n.canonical(blocked["url"]))
        self.assertIsNone(n.canonical("https://www.google.com/url?url=https%3A%2F%2Fwww.theverge.com%2Fstory"))
        self.assertFalse(n.fresh(blocked, NOW))
        self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.merge([blocked], [], NOW), [])
        self.assertEqual(n.merge([], [blocked], NOW), [])
        result = n.merge([blocked, allowed], [], NOW)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["sources"], ["Reuters"])
        self.assertFalse(n.urgent(result[0]))
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>AI report</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://www.google.com/url?url=https%3A%2F%2Fwww.theverge.com%2Fstory"/>
          <content>Artificial intelligence news.</content></entry></feed>"""
        self.assertEqual(n.parse_feed(atom, "Google Alerts", NOW), [])

    def test_excluded_wired_cannot_reappear(self):
        self.assertNotIn("WIRED", dict(n.PUBLIC_FEEDS))
        self.assertNotIn("WIRED", n.TRUSTED.values())
        self.assertNotIn("WIRED", n.SOURCE_HOME)
        blocked = story(source="WIRED", url="https://www.wired.com/story")
        allowed = story(url="https://www.reuters.com/tech/story")
        allowed["sources"].append("WIRED")
        self.assertIsNone(n.canonical(blocked["url"]))
        self.assertIsNone(n.canonical("https://www.google.com/url?url=https%3A%2F%2Fwww.wired.com%2Fstory"))
        self.assertFalse(n.fresh(blocked, NOW))
        self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.merge([blocked], [], NOW), [])
        self.assertEqual(n.merge([], [blocked], NOW), [])
        result = n.merge([blocked, allowed], [], NOW)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["sources"], ["Reuters"])
        self.assertFalse(n.urgent(result[0]))
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>AI report</title><published>2026-12-28T19:00:00Z</published>
          <link href="https://www.google.com/url?url=https%3A%2F%2Fwww.wired.com%2Fstory"/>
          <content>Artificial intelligence news.</content></entry></feed>"""
        self.assertEqual(n.parse_feed(atom, "Google Alerts", NOW), [])

    def test_excluded_jacobin_cannot_reappear_from_direct_google_or_cache(self):
        for url in ("https://jacobin.com/article", "https://www.jacobin.com/article",
                    "https://news.jacobin.com/article",
                    "https://www.google.com/url?url=https%3A%2F%2Fjacobin.com%2Farticle"):
            self.assertEqual(n.canonical_result(url), (None, "excluded_publisher"))
        direct = story(url="https://jacobin.com/article", source="jacobin.com")
        opaque = self.google_story("jacobin", publisher_url="https://jacobin.com/", source="jacobin.com")
        for blocked in (direct, opaque):
            self.assertFalse(n.fresh(blocked, NOW))
            self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.preview_candidates([opaque], {}, NOW), [])
        allowed = story(url="https://www.reuters.com/ai/article")
        allowed["sources"].extend(["Jacobin", "jacobin.com", "news.jacobin.com"])
        self.assertEqual(n.merge([direct, opaque], [allowed], NOW)[0]["sources"], ["Reuters"])
        self.assertEqual(len(n.merge([direct, opaque], [allowed], NOW)), 1)
        rss = b"""<rss><channel><item><title>AI story</title>
          <link>https://news.google.com/rss/articles/jacobin</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>
          <source url="https://www.jacobin.com/">Jacobin</source></item></channel></rss>"""
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(n.parse_feed(rss, "Google News", NOW), [])
        self.assertIn("excluded_publisher=1", log.getvalue())

    def test_excluded_natesilver_cannot_reappear_from_direct_google_or_cache(self):
        for url in ("https://natesilver.net/article", "https://www.natesilver.net/article",
                    "https://news.natesilver.net/article",
                    "https://www.google.com/url?url=https%3A%2F%2Fnatesilver.net%2Farticle"):
            self.assertEqual(n.canonical_result(url), (None, "excluded_publisher"))
        direct = story(url="https://natesilver.net/article", source="natesilver.net")
        opaque = self.google_story("natesilver", publisher_url="https://natesilver.net/", source="natesilver.net")
        for blocked in (direct, opaque):
            self.assertFalse(n.fresh(blocked, NOW))
            self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.preview_candidates([opaque], {}, NOW), [])
        allowed = story(url="https://www.reuters.com/ai/article")
        allowed["sources"].extend(["Nate Silver", "natesilver.net", "news.natesilver.net"])
        self.assertEqual(n.merge([direct, opaque], [allowed], NOW)[0]["sources"], ["Reuters"])
        self.assertEqual(len(n.merge([direct, opaque], [allowed], NOW)), 1)
        rss = b"""<rss><channel><item><title>AI story</title>
          <link>https://news.google.com/rss/articles/natesilver</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>
          <source url="https://www.natesilver.net/">Nate Silver</source></item></channel></rss>"""
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(n.parse_feed(rss, "Google News", NOW), [])
        self.assertIn("excluded_publisher=1", log.getvalue())

    def test_excluded_wsj_cannot_reappear_from_direct_google_or_cache(self):
        self.assertNotIn("The Wall Street Journal", n.TRUSTED.values())
        self.assertNotIn("The Wall Street Journal", n.SOURCE_HOME)
        for url in ("https://wsj.com/article", "https://www.wsj.com/article",
                    "https://news.wsj.com/article",
                    "https://www.google.com/url?url=https%3A%2F%2Fwww.wsj.com%2Farticle"):
            self.assertEqual(n.canonical_result(url), (None, "excluded_publisher"))
        direct = story(url="https://www.wsj.com/article", source="The Wall Street Journal")
        opaque = self.google_story("wsj", publisher_url="https://www.wsj.com/", source="The Wall Street Journal")
        for blocked in (direct, opaque):
            self.assertFalse(n.fresh(blocked, NOW))
            self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.preview_candidates([opaque], {}, NOW), [])
        allowed = story(url="https://www.reuters.com/ai/article")
        allowed["sources"].extend(["The Wall Street Journal", "WSJ", "wsj.com", "news.wsj.com"])
        merged = n.merge([direct, opaque], [allowed], NOW)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["sources"], ["Reuters"])
        rss = b"""<rss><channel><item><title>AI story</title>
          <link>https://news.google.com/rss/articles/wsj</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>
          <source url="https://www.wsj.com/">The Wall Street Journal</source></item></channel></rss>"""
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(n.parse_feed(rss, "Google News", NOW), [])
        self.assertIn("excluded_publisher=1", log.getvalue())

    def test_excluded_newscientist_cannot_reappear_from_direct_google_or_cache(self):
        self.assertNotIn("New Scientist", n.TRUSTED.values())
        self.assertNotIn("New Scientist", n.SOURCE_HOME)
        for url in ("https://newscientist.com/article", "https://www.newscientist.com/article",
                    "https://news.newscientist.com/article",
                    "https://www.google.com/url?url=https%3A%2F%2Fwww.newscientist.com%2Farticle"):
            self.assertEqual(n.canonical_result(url), (None, "excluded_publisher"))
        direct = story(url="https://www.newscientist.com/article", source="New Scientist")
        opaque = self.google_story("newscientist", publisher_url="https://www.newscientist.com/", source="New Scientist")
        for blocked in (direct, opaque):
            self.assertFalse(n.fresh(blocked, NOW))
            self.assertEqual(n.curate([blocked], NOW), [])
        self.assertEqual(n.preview_candidates([opaque], {}, NOW), [])
        allowed = story(url="https://www.reuters.com/ai/article")
        allowed["sources"].extend(["New Scientist", "NewScientist", "newscientist.com", "news.newscientist.com"])
        merged = n.merge([direct, opaque], [allowed], NOW)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["sources"], ["Reuters"])
        rss = b"""<rss><channel><item><title>AI story</title>
          <link>https://news.google.com/rss/articles/newscientist</link>
          <pubDate>Mon, 28 Dec 2026 19:00:00 GMT</pubDate>
          <source url="https://www.newscientist.com/">New Scientist</source></item></channel></rss>"""
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(n.parse_feed(rss, "Google News", NOW), [])
        self.assertIn("excluded_publisher=1", log.getvalue())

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
                self.assertIn('mailto:?', html)
                self.assertIn('href="https://www.linkedin.com/company/extremebrain/" target="_blank" rel="noopener noreferrer"', html)
                self.assertIn("content removal requests", html)
                self.assertIn("Contact us on LinkedIn", html)
                self.assertIn(story()["excerpt"], html)
                self.assertIn("Brief previews may come from public source feeds", html)
                self.assertIn("Last 24 Hours",html)
                self.assertIn('target="_blank"',html)
                self.assertEqual(html.count('<section class="column"'),3)
                self.assertEqual(html.count('class="read-more"'),1)
                self.assertEqual(html.count('class="share-link"'), 1)
                self.assertTrue((root/"_site/assets/brain-in-a-jar.webp").exists())
                self.assertTrue((root/"_site/assets/auto-refresh.js").exists())
                self.assertIn('src="assets/auto-refresh.js"', html)
                marker = n.load_json(root/"_site/edition.json", {})
                self.assertEqual(marker["edition"], n.iso(NOW))
                self.assertIn(f'datetime="{marker["edition"]}">Dec 28, 2:00 PM CT</time>', html)
                self.assertNotIn(">Updated ", html)
                archive = n.load_json(root/"news/short-links.json", {})
                code = next(iter(archive))
                redirect = root/"_site"/"s"/code/"index.html"
                self.assertIn('content="0; url=https://www.reuters.com/a"', redirect.read_text())
                n.render([story(url="https://www.reuters.com/new")], NOW)
                self.assertTrue(redirect.exists(), "Aged-out article lost its redirect")
                self.assertEqual(n.load_json(root/"news/short-links.json", {})[code], story()["url"])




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
        self.assertIn("advanced business", item["excerpt"])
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
