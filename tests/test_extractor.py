"""Unit and property tests for Article_Extractor (images, videos, text, redirects)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from hypothesis import given, settings, strategies as st

from src.article_extractor import Article_Extractor
from src.models import Article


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


class CountingHttpClient:
    def __init__(self, responses: dict[str, FakeResponse] | None = None) -> None:
        self._responses = responses or {}
        self.get_calls: list[str] = []

    def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> FakeResponse:
        self.get_calls.append(url)
        return self._responses.get(url, FakeResponse(status_code=404))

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


@given(bad_pattern=st.sampled_from(["1x1", "pixel", "track", "logo", "sprite"]))
@settings(max_examples=100)
def test_property_image_validation_rejects_bad_patterns_and_tiny_dims(bad_pattern: str) -> None:
    ext = Article_Extractor(CountingHttpClient(), min_width=200, min_height=200)
    assert not ext.is_valid_image(f"https://cdn.example.com/{bad_pattern}/photo.jpg")
    assert not ext.is_valid_image("https://cdn.example.com/img_100x80.jpg")
    assert not ext.is_valid_image("ftp://cdn.example.com/photo.jpg")
    assert ext.is_valid_image("https://cdn.example.com/uploads/story_800x600.jpg")


@given(
    slot=st.sampled_from(["enclosure", "media", "rss_image"]),
    slug=st.text(alphabet="abcdefghjkmnpqrstuvwyz", min_size=4, max_size=12).filter(
        lambda s: not any(p in s for p in ("logo", "track", "pixel", "sprite", "icon", "avatar"))
    ),
)
@settings(max_examples=100)
def test_property_og_image_fetch_is_lazy(slot: str, slug: str) -> None:
    http = CountingHttpClient()
    ext = Article_Extractor(http)
    url = f"https://cdn.news.am/photos/{slug}_800x600.jpg"
    art = Article(
        title="Test",
        description="Desc",
        link="https://news.am/eng/news/999.html",
        guid="999",
        published="",
        source="News.am",
        pipeline="general",
        enclosure_url=url if slot == "enclosure" else "",
        media_url=url if slot == "media" else "",
        rss_image_url=url if slot == "rss_image" else "",
    )
    img = ext.extract_image(art, timeout=5.0)
    assert img == url
    assert len(http.get_calls) == 0


def test_enriched_extracts_redirect_video_image_and_lead_text() -> None:
    gnews_url = "https://news.google.com/rss/articles/CBMiTest"
    real_url = "https://www.antaranews.com/berita/456789/kebijakan-ekonomi-baru"
    html = """
    <html>
      <head>
        <link rel="canonical" href="https://www.antaranews.com/berita/456789/kebijakan-ekonomi-baru" />
        <meta property="og:image" content="https://cdn.antaranews.com/cache/1200x800/photo.jpg" />
        <meta property="og:video" content="https://cdn.antaranews.com/video/clip.mp4" />
      </head>
      <body>
        <nav><p>Menu navigasi yang seharusnya dilewati karena berada di dalam nav tag.</p></nav>
        <article>
          <p>Short tag.</p>
          <p>Jakarta - Pemerintah Indonesia mengumumkan paket kebijakan ekonomi baru untuk menjaga stabilitas rupiah dan daya beli masyarakat di kuartal mendatang.</p>
          <p>Menteri Keuangan menyatakan bahwa stimulus tersebut difokuskan pada sektor pangan, energi, serta perlindungan pekerja migran Indonesia di luar negeri.</p>
          <iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>
        </article>
      </body>
    </html>
    """
    http = CountingHttpClient(
        {gnews_url: FakeResponse(status_code=200, text=html, url=real_url)}
    )
    ext = Article_Extractor(http)
    art = Article(
        title="Kebijakan Ekonomi Baru",
        description="Ringkasan singkat",
        link=gnews_url,
        guid="id-1",
        published="",
        source="Antara News",
        pipeline="indonesia",
    )

    media = ext.extract_enriched(art, timeout=10.0, max_chars=1800, include_video=True)
    assert media.resolved_url == real_url
    assert media.image_url == "https://cdn.antaranews.com/cache/1200x800/photo.jpg"
    assert media.video_url == "https://cdn.antaranews.com/video/clip.mp4"
    assert media.video_embed_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert "paket kebijakan ekonomi baru" in media.article_text
    assert "Menu navigasi" not in media.article_text
    assert len(http.get_calls) == 1


def test_enriched_extracts_html5_video_and_youtube_embed() -> None:
    url = "https://news.am/eng/news/777.html"
    html = """
    <html>
      <body>
        <article>
          <p>Yerevan officials unveiled a new public transit initiative across central districts with expanded electric bus routes starting next month.</p>
          <video><source src="/media/yerevan_bus.mp4" type="video/mp4" /></video>
          <iframe src="//www.youtube.com/embed/abcDEF12345"></iframe>
        </article>
      </body>
    </html>
    """
    http = CountingHttpClient({url: FakeResponse(status_code=200, text=html, url=url)})
    ext = Article_Extractor(http)
    art = Article(
        title="Yerevan Transit",
        description="",
        link=url,
        guid="777",
        published="",
        source="News.am",
        pipeline="general",
    )
    media = ext.extract_enriched(art, timeout=5.0)
    assert media.video_url == "https://news.am/media/yerevan_bus.mp4"
    assert media.video_embed_url == "https://www.youtube.com/watch?v=abcDEF12345"


def test_enriched_falls_back_to_jsonld_and_article_img() -> None:
    url_ld = "https://www.cnnindonesia.com/nasional/1"
    html_ld = """
    <html><head>
      <script type="application/ld+json">
        {"@type": "NewsArticle", "image": {"url": "https://cdn.cnnindonesia.com/hero_1200x675.jpg"}}
      </script>
    </head><body><article><p>Pemerintah mengumumkan langkah strategis penguatan ekonomi nasional tahun ini.</p></article></body></html>
    """
    url_img = "https://hetq.am/en/article/2"
    html_img = """
    <html><body>
      <nav><img src="https://hetq.am/logo.png" /></nav>
      <article>
        <img width="50" height="50" src="https://hetq.am/tiny.jpg" />
        <img data-src="https://hetq.am/uploads/courtroom_1280x720.jpg" />
        <p>Investigators in Yerevan presented new findings regarding the procurement case.</p>
      </article>
    </body></html>
    """
    http = CountingHttpClient(
        {
            url_ld: FakeResponse(status_code=200, text=html_ld, url=url_ld),
            url_img: FakeResponse(status_code=200, text=html_img, url=url_img),
        }
    )
    ext = Article_Extractor(http)

    m1 = ext.extract_enriched(
        Article("T", "", url_ld, "1", "", "CNN Indonesia", "indonesia"), timeout=5.0
    )
    assert m1.image_url == "https://cdn.cnnindonesia.com/hero_1200x675.jpg"

    m2 = ext.extract_enriched(
        Article("T", "", url_img, "2", "", "Hetq", "crime"), timeout=5.0
    )
    assert m2.image_url == "https://hetq.am/uploads/courtroom_1280x720.jpg"
