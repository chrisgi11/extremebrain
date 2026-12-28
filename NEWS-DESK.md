# Extreme Brain News Desk

A rolling, 24-hour, three-column newspaper. The workflow uses Python's standard library and GitHub Actions. Automatic original summaries are optional and require a separately billed OpenAI API key; collection and publishing remain functional without it.

## Schedule (America/Chicago or any time zone)
Collection at :07, :22, :37 and :52 each hour (GitHub schedules are UTC, but each minute offset is the same in Central Time). Evaluation at :07 and :37; scheduled publication at :07 when the edition has changed. A corroborated urgent story or an expired published story may prompt an earlier update on a collection run. GitHub's cron scheduler is best-effort and may run late.

The rolling window is measured from the publication timestamp in a trusted source feed. Items at or beyond 24 hours are removed on the next successful run; identical or substantially overlapping headlines are merged and later duplicates do not reset their age. The site shows Central Time. An open browser checks a lightweight publication marker every 15 minutes and reloads only when a newer edition is live. Background tabs may be throttled by the browser; an overdue check runs when the tab becomes visible again. Failed checks never reload the page. Each item has a headline linking directly to the article, a source name linking to its publisher homepage, a publication date, and a Read More link. All external links open in a new tab. Headlines, source links and Read More use a muted blue. Original summaries should be 40–75 words, with accurate attribution and no separate Why It Matters. If adequate source information or a validated summary is unavailable, show the headline and links only; never fill the gap with copied publisher previews or invented context.

## One-time setup

1. In **Settings → Pages → Build and deployment → Source**, select **GitHub Actions**. The existing custom domain and HTTPS settings should remain unchanged.
2. In **Settings → Secrets and variables → Actions → New repository secret**, create `GOOGLE_ALERTS_FEED` with Chris's Google Alerts Atom feed URL as its value. Never commit it to this public repository.
3. In **Actions → Extreme Brain News Desk → Run workflow**, select `main` and run. Verify the deployment succeeded, the domain still works, and the source count in the collection log is reasonable.

Public supplementary sources are direct AI/technology feeds from Ars Technica, The Verge, TechCrunch, WIRED, MIT Technology Review, MIT News, OpenAI and Google DeepMind. CIO, Computerworld and InformationWeek supply broader enterprise technology coverage; these feeds are filtered to AI-related headlines and feed descriptions. Anthropic is also monitored directly through its official newsroom (no native RSS required). Dated listing rows are checked for recent announcements; publication metadata is preferred, and a date-only listing uses a conservative UTC-midnight cutoff with a date-only label. Old or undated stories are not promoted as fresh, and an unavailable or changed newsroom is treated as a non-blocking source failure. The Google Alerts feed is filtered to recognized publisher domains and AI/technology topics. Failures are logged by feed name and error type, never by private URL. If all feeds fail, the workflow retains the last successful edition. When one or more feeds succeed, the news desk continues with available feeds and recently cached articles.

### Optional automated editorial summaries

In GitHub **Settings → Secrets and variables → Actions**, add a repository secret named `EXTREME_BRAIN_OPENAI_API_KEY`, but only after approving API billing. Never commit the key or paste it into a chat. The default model is `gpt-4.1-mini`; it can be overridden with the `EXTREME_BRAIN_SUMMARY_MODEL` workflow environment variable. Automatic generation is disabled when the key is absent. The pipeline sends only a bounded portion of public RSS/feed or newsroom material (not the private Alerts feed URL or article bodies scraped from webpages). It does not try to access paywalls. Source material with fewer than 45 words is skipped, and the model can decline when details are insufficient. A single batch of at most 12 new stories is attempted per publication run; valid summaries and attempt fingerprints are cached to prevent repeated processing of unchanged evidence. No retries are performed within a run, and errors do not block publication. Summaries are labeled as AI-generated. Word count, copied phrase checks and output formatting are validated; those checks are not proof of factual accuracy. For consequential or disputed developments, prefer explicitly reviewed summaries.

## Operating model

- The static `index.html` remains the newspaper template and a last-known manual edition if Pages is still branch-published. Keep the `NEWS-START` and `NEWS-END` markers. The About Us and Copyright & Attribution footer remains outside the replaced news area.
- The workflow writes only the public, curated site files to its deployment artifact. The source repository stores state and last successful publication separately under `news/`.
- The last successful publication snapshot is recorded after deployment. Source state is committed before deploying; a failed deployment is retried on a subsequent hourly run. GitHub Actions commits use the restricted repository token, not a personal access token. These commits do not recursively trigger the workflow.
- Enterprise AI coverage includes corporate adoption, implementation, pilots, operational use, workforce impact, productivity and business investment. A bounded title/feed-description heuristic looks for AI, business context and adoption-related terms, adds a modest ranking bonus, and labels qualifying Technology & Industry stories “Enterprise AI.” Security & Policy takes precedence. This is a relevance signal, not verification of actual deployment or claimed results.
- The pipeline ranks eligible stories using recency, relevant terms, source trust, and corroboration; priority publishing requires more than one trusted publisher and an urgent-event term. These are deterministic editorial heuristics, not independent fact-checking or a guarantee that all important stories are captured.
- Unit tests run first. A feed outage, failed validation, a missing logo/site asset, or a conflicting push does not replace the live site with an incomplete page. Review runs and warning counts in GitHub Actions.
- The logo, favicon and existing editorial style are preserved. Original commentary can be added separately with a clearly identified author and Commentary label, without writing it into a news feed; the deployment also copies a future `commentary/` directory if one is present.
- If the repository has no activity for 60 days, GitHub may disable scheduled workflows. Periodically review the Actions status.


## Copyright and editorial policy (reviewed December 28, 2026)

- Extreme Brain is an independent, free-to-read link digest. No advertising or subscriptions; revisit rights and any applicable source-specific terms before changing that model. The footer does not publish a contact email or offer a removal form. The notice identifies third-party rights; it is not a license or legal safe harbor.
- Publisher/domain allowlisting is an editorial trust decision, not a permission grant. Google Alerts is a discovery service, not a syndication license; see [Google Terms](https://policies.google.com/terms). Do not assume fair use based on word count, attribution, nonprofit status or feed availability. See the [U.S. Copyright Office Fair Use Index](https://www.copyright.gov/fair-use/).
- Editorial decision: use original factual summaries instead of republishing publisher-written previews. Public feed text is transient input only and is not committed or displayed. Source-specific RSS permissions do not automatically cover all materials or public usage. Do not republish full articles, photographs, or publisher logos. Verify original editorial facts before publication.

| Feed/source | Rights review and limitations |
| --- | --- |
| Ars Technica | [Reprints policy](https://arstechnica.com/reprints/) restricts online republication; no blanket excerpt permission confirmed. |
| The Verge | [Licensing guidance](https://corp.voxmedia.com/licensing/) distinguishes linking from licensing and identifies a separate PMX contact for The Verge; excerpt republication not confirmed. |
| TechCrunch | [RSS terms](https://techcrunch.com/rss-terms-of-use/) permit limited feed display subject to attribution, direct links and additional conditions; not a broad republication permission. |
| WIRED | [Reuse permissions](https://www.wired.com/about/feedback/) lists licensing contacts; no blanket excerpt permission confirmed. |
| MIT Technology Review | [Republication/licensing](https://www.technologyreview.com/republishing/) provides licensing options; no blanket excerpt permission confirmed. |
| MIT News | [Republication terms](https://news.mit.edu/terms-of-use) specify required credit and conditions for syndicated stories; no blanket excerpt permission confirmed. |
| OpenAI | [Terms of use](https://openai.com/policies/terms-of-use/) govern services; no specific news-feed republication permission verified. Public-preview permission not confirmed. |
| Google DeepMind | [Google Terms](https://policies.google.com/terms) distinguish third-party content rights; no specific news-feed republication permission verified. Public-preview permission not confirmed. |
| Anthropic | [Legal center](https://www.anthropic.com/legal) provides applicable service policies; no newsroom republication permission verified. Official public listing and article publication metadata used for discovery. |
| CIO | [Foundry terms](https://www.cio.com/terms-of-service/) restrict republication and commercial linking; public-preview permission not confirmed even for a noncommercial digest. |
| Computerworld | [Republication permissions](https://www.computerworld.com/contact-us/) and [Foundry reuse licensing](https://foundryco.com/about-us/licensing/) identify licensing requirements; no blanket excerpt permission confirmed. |
| InformationWeek | [TechTarget RSS terms](https://rss.techtarget.com/) describe personal/noncommercial use and attribution; applicability to the particular InformationWeek endpoint isn't established. Public-preview permission not confirmed. |
| Other Google Alerts publishers | No blanket republication permission assumed. Review source terms before wider use or monetization. |

### Independently written or authorized summaries

The optional `scripts/editorial-summaries.json` file starts empty. It is intentionally separate from automated collection and its data is not copied wholesale into the Pages artifact. To add a verified, independently written factual summary, supply a record in its `items` array with `url` (exact canonical article URL), `summary` (up to 500 characters), and `kind` set to `original`. Original summaries are labeled Extreme Brain summary. For a specifically authorized summary, use `kind` set to `authorized`, the approved text, `credit` (the required display credit), and `permission` (a non-confidential reference to the documented permission). Do not put private correspondence or personal details in the public repository. Check and comply with all permission conditions; the code validates fields, not the legality of the permission. Changing the file triggers the existing scripts-path publication workflow. Only fresh articles that match the record URL display the summary.

Generated summaries are optional. The rolling state and publication snapshot contain headline and link metadata and accepted original AI summaries, not raw feed descriptions; the rolling state additionally contains internal attempt fingerprints. Old preview fields are discarded on collection. Prior Git history is not rewritten.

