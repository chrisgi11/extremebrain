import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import news_pipeline as n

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

    def test_xml_and_excerpt_safety(self):
        with self.assertRaises(ValueError): n.parse_feed(b'<!DOCTYPE rss><rss/>',"A",NOW)
        self.assertEqual(n.teaser(" ".join(["word"]*40),"Title","Source").count("word"),22)
        self.assertEqual(n.teaser("Title Source","Title","Source"),"")
        self.assertNotIn("bad",n.clean("<script>bad</script><p>Good</p>"))

    def test_render_keeps_branding_and_three_columns(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            (root/"index.html").write_text((n.ROOT/"index.html").read_text())
            (root/"assets").mkdir()
            for f in ["CNAME","favicon.ico","favicon.png","apple-touch-icon.png","assets/brain-in-a-jar.webp"]:
                (root/f).write_text("test asset")
            with patch.object(n,"ROOT",root), patch.object(n,"SITE",root/"_site"):
                n.render([story()],NOW)
                html=(root/"_site/index.html").read_text()
                self.assertIn("Commentary",html)
                self.assertIn("Last 24 Hours",html)
                self.assertIn('target="_blank"',html)
                self.assertEqual(html.count('<section class="column"'),3)
                self.assertEqual(html.count('class="read-more"'),1)
                self.assertTrue((root/"_site/assets/brain-in-a-jar.webp").exists())

if __name__=="__main__": unittest.main()
