"""Article_Extractor: image, video, full lead text, and redirect extraction.

Provides two levels of extraction:
1. ``extract_image(article, timeout)`` — lightweight image-only lookup that
   checks RSS candidates first and only fetches HTML lazily if needed.
2. ``extract_enriched(article, timeout, max_chars, include_video)`` — single
   best-effort HTTP fetch for winning articles that extracts:
   - resolved canonical URL (including Google News redirect resolution),
   - validated image URL (RSS candidates + ``og:image`` / ``twitter:image``),
   - direct playable video URL (RSS video enclosure / ``og:video`` / ``<video>``),
   - watchable embedded video link (YouTube / Vimeo iframes or ``og:video``),
   - clean lead paragraphs of the article body for grounded Gemini rewriting.

All extraction is best-effort and never raises out of public methods.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from src.models import Article, ArticleMedia, HttpClient

DEFAULT_REJECT_PATTERNS: list[str] = [
    "1x1",
    "pixel",
    "track",
    "logo",
    "sprite",
    "avatar",
    "icon",
]

_DIMENSION_RE = re.compile(r"(\d{1,5})\s*[x\u00d7]\s*(\d{1,5})", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_DIRECT_VIDEO_EXTS = (".mp4", ".webm", ".mov", ".m4v")
_YOUTUBE_ID_RE = re.compile(
    r"(?:youtube\.com/(?:embed/|watch\?v=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_VIMEO_ID_RE = re.compile(r"(?:player\.)?vimeo\.com/(?:video/)?(\d+)")
_META_REFRESH_RE = re.compile(r"url\s*=\s*['\"]?([^'\";\s]+)", re.IGNORECASE)


class Article_Extractor:
    """Extracts validated images, videos, canonical URLs, and clean article text."""

    def __init__(
        self,
        http: HttpClient,
        min_width: int = 200,
        min_height: int = 200,
        reject_patterns: list[str] | None = None,
    ) -> None:
        self._http = http
        self._min_width = min_width
        self._min_height = min_height
        self._reject_patterns = [
            p.lower()
            for p in (
                reject_patterns
                if reject_patterns is not None
                else DEFAULT_REJECT_PATTERNS
            )
        ]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def extract_image(self, article: Article, timeout: float) -> str | None:
        """Return a validated image URL or ``None`` (lazy HTML fetch only if needed)."""
        rss_img = self._first_valid_rss_image(article)
        if rss_img:
            return rss_img

        html_text, final_url = self._fetch_html(article.link, timeout)
        if not html_text:
            return None

        og_image = self._parse_og_image(html_text, base_url=final_url or article.link)
        if og_image and self.is_valid_image(og_image):
            return og_image
        return None

    def extract_enriched(
        self,
        article: Article,
        timeout: float,
        max_chars: int = 1800,
        include_video: bool = True,
    ) -> ArticleMedia:
        """Fetch article HTML once to extract image, video, text, and resolved URL.

        Never raises; on fetch/parse errors falls back to RSS-level media and
        the original ``article.link``.
        """
        rss_img = self._first_valid_rss_image(article)
        rss_vid, rss_embed = self._first_valid_rss_video(article) if include_video else (None, None)

        html_text, final_url = self._fetch_html(article.link, timeout)
        resolved_url = final_url or article.link

        if not html_text:
            return ArticleMedia(
                image_url=rss_img,
                video_url=rss_vid,
                video_embed_url=rss_embed,
                article_text="",
                resolved_url=resolved_url,
            )

        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(html_text, "html.parser")
        except Exception:
            return ArticleMedia(
                image_url=rss_img,
                video_url=rss_vid,
                video_embed_url=rss_embed,
                article_text="",
                resolved_url=resolved_url,
            )

        # Follow meta-refresh or canonical URL for Google News wrappers.
        canonical = self._extract_canonical_url(soup, resolved_url)
        if canonical and not _is_google_news_url(canonical):
            resolved_url = canonical

        image_url = rss_img
        if not image_url:
            for candidate in self._extract_html_image_candidates(soup, resolved_url):
                if self.is_valid_image(candidate):
                    image_url = candidate
                    break

        video_url = rss_vid
        video_embed_url = rss_embed
        if include_video and not video_url:
            page_vid, page_embed = self._extract_page_video(soup, resolved_url)
            if page_vid:
                video_url = page_vid
            if not video_embed_url and page_embed:
                video_embed_url = page_embed

        article_text = self._extract_lead_text(soup, max_chars=max_chars)

        return ArticleMedia(
            image_url=image_url,
            video_url=video_url,
            video_embed_url=video_embed_url,
            article_text=article_text,
            resolved_url=resolved_url,
        )

    def is_valid_image(self, url: str) -> bool:
        """Validate a candidate image URL."""
        if not url or not isinstance(url, str):
            return False

        candidate = url.strip()
        if not candidate:
            return False

        parts = urlsplit(candidate)
        if parts.scheme.lower() not in ("http", "https"):
            return False
        if not parts.netloc:
            return False

        lowered = candidate.lower()
        for pattern in self._reject_patterns:
            if pattern and pattern in lowered:
                return False

        for match in _DIMENSION_RE.finditer(lowered):
            width = int(match.group(1))
            height = int(match.group(2))
            if width < self._min_width or height < self._min_height:
                return False

        return True

    def is_direct_video(self, url: str) -> bool:
        """Return True if ``url`` is an http(s) direct playable video file."""
        if not url or not isinstance(url, str):
            return False
        candidate = url.strip()
        parts = urlsplit(candidate)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            return False
        path = parts.path.lower()
        return any(path.endswith(ext) for ext in _DIRECT_VIDEO_EXTS)

    @staticmethod
    def normalize_video_embed(url: str) -> str | None:
        """Normalize YouTube/Vimeo embed URLs into clean watchable links."""
        if not url or not isinstance(url, str):
            return None
        candidate = url.strip()
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        parts = urlsplit(candidate)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            return None

        yt = _YOUTUBE_ID_RE.search(candidate)
        if yt:
            return f"https://www.youtube.com/watch?v={yt.group(1)}"

        vm = _VIMEO_ID_RE.search(candidate)
        if vm:
            return f"https://vimeo.com/{vm.group(1)}"

        return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _first_valid_rss_image(self, article: Article) -> str | None:
        for candidate in (
            article.enclosure_url,
            article.media_url,
            article.rss_image_url,
        ):
            if candidate and self.is_valid_image(candidate):
                return candidate
        return None

    def _first_valid_rss_video(self, article: Article) -> tuple[str | None, str | None]:
        direct: str | None = None
        embed: str | None = None
        for candidate in (
            article.enclosure_video_url,
            article.media_video_url,
        ):
            if not candidate:
                continue
            if not direct and self.is_direct_video(candidate):
                direct = candidate
            elif not embed:
                norm = self.normalize_video_embed(candidate)
                if norm:
                    embed = norm
        return direct, embed

    def _fetch_html(self, link: str, timeout: float) -> tuple[str | None, str]:
        """Download HTML and return ``(html_text, final_url)``."""
        if not link:
            return None, ""

        try:
            response = self._http.get(
                link,
                timeout=timeout,
                headers={"User-Agent": "ArmeniaUpdateBot/2.0 (+https://t.me/ArmeniaUpdateID)"},
            )
        except TypeError:
            try:
                response = self._http.get(link, timeout=timeout)
            except Exception:
                return None, link
        except Exception:
            return None, link

        status = getattr(response, "status_code", None)
        if status is not None and not (200 <= status < 300):
            return None, link

        final_url_obj = getattr(response, "url", None)
        final_url = str(final_url_obj) if final_url_obj else link

        html_text = getattr(response, "text", None)
        if not html_text or not isinstance(html_text, str):
            return None, final_url

        return html_text, final_url

    def _parse_og_image(self, html_text: str, base_url: str) -> str | None:
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(html_text, "html.parser")
            return self._extract_meta_image(soup, base_url)
        except Exception:
            return None

    @staticmethod
    def _extract_meta_image(soup: object, base_url: str) -> str | None:
        for attrs in (
            {"property": "og:image"},
            {"property": "og:image:secure_url"},
            {"name": "twitter:image"},
            {"name": "twitter:image:src"},
        ):
            tag = soup.find("meta", attrs=attrs)  # type: ignore[attr-defined]
            if tag is not None:
                content = tag.get("content")
                if content and isinstance(content, str) and content.strip():
                    return urljoin(base_url, content.strip())
        return None

    def _extract_html_image_candidates(
        self, soup: object, base_url: str
    ) -> list[str]:
        """Collect image candidates in priority order: meta tags -> JSON-LD -> article <img>."""
        candidates: list[str] = []

        # 1) Open Graph / Twitter meta tags
        meta_img = self._extract_meta_image(soup, base_url)
        if meta_img:
            candidates.append(meta_img)

        # 2) JSON-LD NewsArticle / Article structured data
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):  # type: ignore[attr-defined]
            raw = script.string or script.get_text()
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except Exception:
                continue
            for img_url in _extract_jsonld_images(data):
                candidates.append(urljoin(base_url, img_url))

        # 3) Main <article> / <main> hero <img> elements (supports lazy data-src & srcset)
        container = (
            soup.find("article")  # type: ignore[attr-defined]
            or soup.find("main")  # type: ignore[attr-defined]
            or soup
        )
        for img in container.find_all("img"):
            if img.find_parent(["nav", "footer", "header", "aside"]):
                continue
            try:
                w_attr = int(str(img.get("width", "")).replace("px", "").strip() or 0)
                h_attr = int(str(img.get("height", "")).replace("px", "").strip() or 0)
                if (w_attr and w_attr < self._min_width) or (h_attr and h_attr < self._min_height):
                    continue
            except ValueError:
                pass

            src = _best_img_src(img)
            if src and not src.startswith("data:"):
                candidates.append(urljoin(base_url, src))

        return candidates

    @staticmethod
    def _extract_canonical_url(soup: object, current_url: str) -> str | None:
        refresh = soup.find("meta", attrs={"http-equiv": re.compile("^refresh$", re.I)})  # type: ignore[attr-defined]
        if refresh is not None:
            content = refresh.get("content") or ""
            match = _META_REFRESH_RE.search(str(content))
            if match:
                return urljoin(current_url, match.group(1).strip())

        link_tag = soup.find("link", attrs={"rel": lambda v: v and "canonical" in v})  # type: ignore[attr-defined]
        if link_tag is not None:
            href = link_tag.get("href")
            if href and isinstance(href, str) and href.strip():
                return urljoin(current_url, href.strip())

        og_url = soup.find("meta", attrs={"property": "og:url"})  # type: ignore[attr-defined]
        if og_url is not None:
            content = og_url.get("content")
            if content and isinstance(content, str) and content.strip():
                return urljoin(current_url, content.strip())

        return None

    def _extract_page_video(
        self, soup: object, base_url: str
    ) -> tuple[str | None, str | None]:
        """Extract ``(direct_video_url, embed_video_url)`` from article HTML."""
        direct: str | None = None
        embed: str | None = None

        for attrs in (
            {"property": "og:video:secure_url"},
            {"property": "og:video:url"},
            {"property": "og:video"},
            {"name": "twitter:player:stream"},
            {"name": "twitter:player"},
        ):
            tag = soup.find("meta", attrs=attrs)  # type: ignore[attr-defined]
            if tag is None:
                continue
            raw = tag.get("content")
            if not raw or not isinstance(raw, str):
                continue
            url = urljoin(base_url, raw.strip())
            if not direct and self.is_direct_video(url):
                direct = url
            elif not embed:
                norm = self.normalize_video_embed(url)
                if norm:
                    embed = norm

        if not direct:
            for video_tag in soup.find_all("video"):  # type: ignore[attr-defined]
                src = video_tag.get("src")
                if src and isinstance(src, str):
                    url = urljoin(base_url, src.strip())
                    if self.is_direct_video(url):
                        direct = url
                        break
                for source_tag in video_tag.find_all("source"):
                    s_src = source_tag.get("src")
                    if s_src and isinstance(s_src, str):
                        url = urljoin(base_url, s_src.strip())
                        if self.is_direct_video(url):
                            direct = url
                            break
                if direct:
                    break

        if not embed:
            for iframe in soup.find_all("iframe"):  # type: ignore[attr-defined]
                src = iframe.get("src") or iframe.get("data-src")
                if src and isinstance(src, str):
                    norm = self.normalize_video_embed(src)
                    if norm:
                        embed = norm
                        break

        return direct, embed

    @staticmethod
    def _extract_lead_text(soup: object, max_chars: int = 1800) -> str:
        """Extract clean lead paragraphs from the article body."""
        if max_chars <= 0:
            return ""
        try:
            container = (
                soup.find("article")  # type: ignore[attr-defined]
                or soup.find("main")  # type: ignore[attr-defined]
                or soup.find("body")  # type: ignore[attr-defined]
                or soup
            )
            paragraphs: list[str] = []
            total = 0
            for p in container.find_all("p"):
                if p.find_parent(["nav", "footer", "header", "aside", "script", "style"]):
                    continue
                text = _WS_RE.sub(" ", p.get_text(" ", strip=True)).strip()
                if len(text) < 40:
                    continue
                paragraphs.append(text)
                total += len(text) + 2
                if total >= max_chars:
                    break
            joined = "\n\n".join(paragraphs)
            if len(joined) > max_chars:
                joined = joined[:max_chars].rsplit(" ", 1)[0].strip()
            return joined
        except Exception:
            return ""


def _extract_jsonld_images(node: object) -> list[str]:
    """Recursively collect image URLs from JSON-LD objects."""
    found: list[str] = []
    if isinstance(node, list):
        for item in node:
            found.extend(_extract_jsonld_images(item))
    elif isinstance(node, dict):
        img = node.get("image") or node.get("thumbnailUrl")
        if isinstance(img, str) and img.strip():
            found.append(img.strip())
        elif isinstance(img, dict):
            url = img.get("url") or img.get("contentUrl")
            if isinstance(url, str) and url.strip():
                found.append(url.strip())
        elif isinstance(img, list):
            for entry in img:
                if isinstance(entry, str) and entry.strip():
                    found.append(entry.strip())
                elif isinstance(entry, dict):
                    url = entry.get("url") or entry.get("contentUrl")
                    if isinstance(url, str) and url.strip():
                        found.append(url.strip())
        graph = node.get("@graph")
        if graph:
            found.extend(_extract_jsonld_images(graph))
    return found


def _best_img_src(img: object) -> str | None:
    """Return the best high-res image URL from an <img> element."""
    get = getattr(img, "get", None)
    if not get:
        return None

    srcset = get("srcset") or get("data-srcset")
    if isinstance(srcset, str) and srcset.strip():
        best_url = ""
        best_w = -1
        for part in srcset.split(","):
            tokens = part.strip().split()
            if not tokens:
                continue
            url = tokens[0]
            width = 0
            if len(tokens) > 1 and tokens[1].endswith("w"):
                try:
                    width = int(tokens[1][:-1])
                except ValueError:
                    width = 0
            if width >= best_w:
                best_w = width
                best_url = url
        if best_url:
            return best_url

    for attr in ("data-original", "data-lazy-src", "data-src", "src"):
        val = get(attr)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _is_google_news_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host == "news.google.com" or host.endswith(".news.google.com")
