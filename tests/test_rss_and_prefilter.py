"""Unit and property tests for RSS_Fetcher and local Prefilter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping
from xml.sax.saxutils import escape

import pytest
from hypothesis import given, settings, strategies as st

from src.models import Article, PipelineConfig
from src.prefilter import matches_keyword, passes_prefilter
from src.rss_fetcher import FeedError, RSS_Fetcher


@dataclass
class FakeResponse:
    status_code: int = 200
    content: bytes = b""
    text: str = ""
    headers: Mapping[str, str] = None  # type: ignore[assignment]
    url: str = ""

    def __post_init__(self) -> None:
        if self.headers is None:
            self.headers = {}

    def json(self) -> Any:
        return {}


class FakeHttpClient:
    def __init__(self, responses: dict[str, FakeResponse | Exception]) -> None:
        self._responses = responses

    def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> FakeResponse:
        val = self._responses[url]
        if isinstance(val, Exception):
            raise val
        return val

    def post(
        self,
        url: str,
        *,
        timeout: float,
        json: Any | None = None,
        data: Any | None = None,
        files: Any | None = None,
    ) -> FakeResponse:
        return FakeResponse()


@given(
    has_title=st.booleans(),
    has_desc=st.booleans(),
    has_link=st.booleans(),
    has_guid=st.booleans(),
    has_pub=st.booleans(),
    title_val=st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", max_size=30),
)
@settings(max_examples=100)
def test_property_rss_field_tolerance(
    has_title: bool,
    has_desc: bool,
    has_link: bool,
    has_guid: bool,
    has_pub: bool,
    title_val: str,
) -> None:
    parts = ["<item>"]
    if has_title:
        parts.append(f"<title>{escape(title_val)}</title>")
    if has_desc:
        parts.append("<description>Summary text</description>")
    if has_link:
        parts.append("<link>https://news.am/eng/news/1.html</link>")
    if has_guid:
        parts.append("<guid>guid-1</guid>")
    if has_pub:
        parts.append("<pubDate>Mon, 01 Jun 2026 10:00:00 GMT</pubDate>")
    parts.append("</item>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<rss version='2.0'><channel><title>Feed</title>{''.join(parts)}</channel></rss>"
    ).encode("utf-8")

    fetcher = RSS_Fetcher(FakeHttpClient({"https://example.com/rss": FakeResponse(content=xml)}))
    articles = fetcher.fetch_articles("https://example.com/rss", "general", "News.am", 10, 5.0)
    assert len(articles) == 1
    art = articles[0]
    assert isinstance(art.title, str)
    assert isinstance(art.description, str)
    assert isinstance(art.link, str)
    assert isinstance(art.guid, str)
    assert isinstance(art.published, str)


def test_rss_extracts_video_enclosure_and_google_news_source() -> None:
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
      <channel>
        <title>News</title>
        <item>
          <title>Armenia Police Raid Illegal Casino</title>
          <description>&lt;p&gt;Police &lt;b&gt;arrested&lt;/b&gt; suspects.&lt;/p&gt;</description>
          <link>https://news.google.com/rss/articles/abc</link>
          <source url="https://hetq.am">Hetq Online</source>
          <enclosure url="https://cdn.hetq.am/clips/raid.mp4" type="video/mp4" />
          <media:content url="https://cdn.hetq.am/img/thumb_800x600.jpg" medium="image" />
        </item>
      </channel>
    </rss>"""
    url = "https://news.google.com/rss/search?q=armenia"
    fetcher = RSS_Fetcher(FakeHttpClient({url: FakeResponse(content=xml)}))
    articles = fetcher.fetch_articles(url, "crime", "Google News", 5, 10.0)
    assert len(articles) == 1
    art = articles[0]
    assert art.source == "Hetq Online"
    assert art.description == "Police arrested suspects."
    assert art.enclosure_video_url == "https://cdn.hetq.am/clips/raid.mp4"
    assert art.media_url == "https://cdn.hetq.am/img/thumb_800x600.jpg"


def test_rss_error_handling_raises_feed_error() -> None:
    url = "https://news.am/eng/rss/"
    fetcher_timeout = RSS_Fetcher(FakeHttpClient({url: TimeoutError("timed out")}))
    with pytest.raises(FeedError):
        fetcher_timeout.fetch_articles(url, "general", "News.am", 5, 5.0)

    fetcher_500 = RSS_Fetcher(FakeHttpClient({url: FakeResponse(status_code=503, content=b"err")}))
    with pytest.raises(FeedError):
        fetcher_500.fetch_articles(url, "general", "News.am", 5, 5.0)

    fetcher_bad = RSS_Fetcher(FakeHttpClient({url: FakeResponse(content=b"<<<not xml at all>>>")}))
    with pytest.raises(FeedError):
        fetcher_bad.fetch_articles(url, "general", "News.am", 5, 5.0)


@given(
    keyword=st.sampled_from(["Armenia", "Yerevan", "Corruption", "Korupsi", "Bank Indonesia"]),
    upper_text=st.booleans(),
    upper_kw=st.booleans(),
)
@settings(max_examples=100)
def test_property_prefilter_case_insensitive(
    keyword: str, upper_text: bool, upper_kw: bool
) -> None:
    text = f"Breaking update on {keyword} today"
    t = text.upper() if upper_text else text.lower()
    k = keyword.upper() if upper_kw else keyword.lower()
    assert matches_keyword(t, k)


@given(
    pair=st.sampled_from(
        [
            ("arrest", "arrested"),
            ("arrest", "arrests"),
            ("investigate", "investigation"),
            ("investigate", "investigated"),
            ("raid", "raids"),
            ("prosecution", "prosecutions"),
        ]
    )
)
@settings(max_examples=100)
def test_property_prefilter_word_variants(pair: tuple[str, str]) -> None:
    kw, variant = pair
    assert matches_keyword(f"Authorities reported new {variant} in Yerevan", kw)


@given(in_title=st.booleans())
@settings(max_examples=100)
def test_property_title_and_description_examined(in_title: bool) -> None:
    pipeline = PipelineConfig(
        name="general",
        enabled=True,
        feed_urls=[],
        keywords=["armenia"],
        excluded_topics=[],
        max_fetch=5,
        body_word_limit=120,
    )
    art = Article(
        title="Armenia signs pact" if in_title else "Regional summit concludes",
        description="Details here" if in_title else "Armenia delegation signed the accord",
        link="https://news.am/1",
        guid="1",
        published="",
        source="News.am",
        pipeline="general",
    )
    assert passes_prefilter(art, pipeline)


@given(excluded=st.sampled_from(["archaeology", "football", "zodiak", "selebriti"]))
@settings(max_examples=100)
def test_property_excluded_topics_override_inclusion(excluded: str) -> None:
    pipeline = PipelineConfig(
        name="indonesia",
        enabled=True,
        feed_urls=[],
        keywords=["indonesia", "armenia"],
        excluded_topics=[excluded],
        max_fetch=5,
        body_word_limit=110,
        flag="🇮🇩",
        region="Indonesia",
    )
    art = Article(
        title=f"Indonesia Armenia {excluded} news today",
        description="Major update",
        link="https://antaranews.com/1",
        guid="1",
        published="",
        source="Antara News",
        pipeline="indonesia",
    )
    assert not passes_prefilter(art, pipeline)
