"""Search results, social previews and app details must describe the same pages."""
import json
from pathlib import Path
import re
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://tony-tankoy-bonki.github.io/"
LANGS = {"en": "", "de": "de/", "es": "es/", "fr": "fr/", "it": "it/", "pt-BR": "pt-br/"}


def test_public_search_pages():
    sitemap = ElementTree.parse(ROOT / "sitemap.xml")
    urls = [elem.text for elem in sitemap.findall(".//{*}loc")]
    assert len(urls) == len(set(urls))
    assert f"Sitemap: {BASE}sitemap.xml" in (ROOT / "robots.txt").read_text()
    titles, descriptions = set(), set()
    for url in urls:
        assert url.startswith(BASE + "Hush/") and url.endswith("/")
        html = (ROOT / url.removeprefix(BASE) / "index.html").read_text(encoding="utf-8")
        assert "noindex" not in html and html.count("<h1") == 1, url
        assert re.findall(r'<link rel="canonical" href="([^"]+)"', html) == [url]
        assert f'property="og:url" content="{url}"' in html
        title, = re.findall(r"<title>([^<]+)</title>", html)
        description, = re.findall(r'name="description" content="([^"]+)"', html)
        assert title not in titles and description not in descriptions, url
        titles.add(title)
        descriptions.add(description)
        assert f'property="og:title" content="{title}"' in html
        assert f'property="og:description" content="{description}"' in html
        for data in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
            for entry in json.loads(data)["@graph"]:
                if entry["@type"] == "BreadcrumbList":
                    assert entry["itemListElement"][-1]["item"] == url


@pytest.mark.parametrize("language", LANGS)
def test_home_locales(language):
    html = (ROOT / "Hush" / LANGS[language] / "index.html").read_text(encoding="utf-8")
    assert f'<html lang="{language}">' in html
    links = re.findall(r'hreflang="([^"]+)" href="([^"]+)"', html)
    expected = {lang: BASE + "Hush/" + path for lang, path in LANGS.items()}
    assert dict(links) == {**expected, "x-default": expected["en"]}
    title = re.search(r"<title>([^<]+)</title>", html)[1]
    assert all(term in title for term in ("Hush", "Instagram", "Reels"))
    graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])
    app, = [item for item in graph["@graph"] if item["@type"] == "MobileApplication"]
    assert app["url"] == expected[language]
    assert app["offers"]["price"] == "0"
    assert app["installUrl"] == "https://apps.apple.com/app/id6849283144"
    assert f'name="description" content="{app["description"]}"' in html
    assert re.search(r'<img class="inbox" [^>]*fetchpriority="high"', html)


def test_robots_advertises_and_allows_both_sitemaps():
    robots = RobotFileParser()
    robots.parse((ROOT / "robots.txt").read_text(encoding="utf-8").splitlines())
    maps = [BASE + "sitemap.xml", BASE + "Hush/sitemap.txt"]
    assert set(maps) <= set(robots.site_maps() or [])
    pages = (ROOT / "Hush/sitemap.txt").read_text(encoding="utf-8").splitlines()
    assert pages
    for url in maps + pages:
        assert robots.can_fetch("Googlebot", url), url


def test_text_sitemap_matches_public_urls():
    # Keep the plain text fallback in sync if crawlers cannot fetch the XML.
    tree = ElementTree.parse(ROOT / "sitemap.xml")
    urls = [elem.text for elem in tree.findall(".//{*}loc")]
    assert (ROOT / "Hush/sitemap.txt").read_text(encoding="utf-8").splitlines() == urls


@pytest.mark.parametrize("slug", [
    "stop-doomscrolling-keep-your-friends",
    "use-instagram-just-for-messages",
    "hide-reels-on-instagram",
])
def test_guide_search_preview(slug):
    html = (ROOT / "Hush/guides" / slug / "index.html").read_text(encoding="utf-8")
    graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])
    article, = [item for item in graph["@graph"] if item["@type"] == "Article"]
    assert f'<title>{article["headline"]}</title>' in html
    assert f'<h1>{article["headline"]}</h1>' in html
    assert f'name="description" content="{article["description"]}"' in html
    assert 'href="../instagram-screen-time-calculator/"' in html
