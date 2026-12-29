"""Keep example screens, localization and App Store routes in sync."""
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2]


def campaign(name):
    return f"https://apps.apple.com/app/apple-store/id6849283144?pt=130025585&amp;ct={name}&amp;mt=8"


@pytest.mark.parametrize("language", ["", "es", "de", "fr", "it", "pt-br"])
def test_hush_preview_and_offer(language):
    page = ROOT / "Hush" / language / "index.html"
    html = page.read_text(encoding="utf-8")
    assert html.count('class="btn main"') == 2
    routes = re.findall(r'<a class="btn main" href="([^"]+)" data-launch="([^"]+)">([^<]+)</a>', html)
    assert len(routes) == 2 and routes[0] == routes[1]
    assert routes[0][0] == campaign("HushWeb") and routes[0][1] != routes[0][2]
    assert "Hush Supporter" in html
    assert 'id="supporter"' in html
    icons = re.findall(r'<img src="([^"]*icons/[^"]+)" alt=""', html)
    assert len(icons) == 3
    for icon, name in zip(icons, ["classic", "indigo", "night"]):
        asset = (page.parent / icon).resolve()
        assert asset == ROOT / "Hush/img/icons" / f"{name}.png"
        assert asset.is_file()
    assert html.count("<span>Supporter</span>") == 2
    assert "2027" in html
    assert html.count('name="screen"') == 2
    assert html.count(" checked>") == 1
    for screen in ("inbox", "feed"):
        assert f'id="{screen}"' in html and f'for="{screen}"' in html
        source = re.search(fr'<img class="{screen}" src="([^"]+)" alt="[^"]+"', html)
        assert source
        asset = (page.parent / source[1]).resolve()
        assert asset == ROOT / "social/video/assets" / f"screen-{screen}.png"
        assert asset.is_file()

    qr = re.findall(r'<img class="store-qr" src="([^"]+)"', html)
    assert len(qr) == 1
    assert (page.parent / qr[0]).resolve() == ROOT / "Hush/img/app-store-qr.png"
    assert (page.parent / qr[0]).is_file()


@pytest.mark.parametrize("route,source", [
    ("guides", "HushGuides"),
    ("guides/instagram-screen-time-calculator", "HushTimeCalculator"),
    ("guides/use-instagram-just-for-messages", "HushInboxGuide"),
    ("guides/hide-reels-on-instagram", "HushReelsGuide"),
    ("guides/instagram-posts-from-people-you-follow", "HushFollowingGuide"),
    ("guides/turn-off-suggested-posts-on-instagram", "HushSuggestionsGuide"),
    ("guides/stop-doomscrolling-keep-your-friends", "HushScrollingGuide"),
    ("links", "HushLinks"),
    ("press", "HushPress"),
])
def test_source_and_launch_wording(route, source):
    page = ROOT / "Hush" / route / "index.html"
    html = page.read_text(encoding="utf-8")
    links = re.findall(r'<a [^>]*href="(https://apps.apple.com/[^"]+)"', html)
    assert links == [campaign(source)] * (3 if route == "press" else 1)
    assert 'data-launch="Get it on the App Store">Pre-order on the App Store</a>' in html
    assert re.search(r'<script src="(?:\.\./)+launch\.js"></script>', html)
    if route.startswith("guides"):
        preview = re.search(r'<img class="example" src="([^"]+)" alt="[^"]+"', html)
        assert preview
        asset = (page.parent / preview[1]).resolve()
        assert asset.parent == ROOT / "social/video/assets" and asset.is_file()


def test_calculator_discovery():
    slug = "instagram-screen-time-calculator/"
    url = f"https://tony-tankoy-bonki.github.io/Hush/guides/{slug}"
    assert f"<loc>{url}</loc>" in (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    for route in ["", "guides", "guides/stop-doomscrolling-keep-your-friends"]:
        page = ROOT / "Hush" / route / "index.html"
        assert slug in page.read_text(encoding="utf-8")
    page = ROOT / "Hush/guides" / slug / "index.html"
    html = page.read_text(encoding="utf-8")
    assert f'<link rel="canonical" href="{url}">' in html
    assert 'href="../../#supporter"' in html
    assert '<script src="calculator.js"></script>' in html
