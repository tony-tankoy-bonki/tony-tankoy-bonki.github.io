"""Keep example screens, localization and App Store routes in sync."""
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2]
STORE = "https://apps.apple.com/app/id6849283144"


@pytest.mark.parametrize("language", ["", "es", "de", "fr", "it", "pt-br"])
def test_hush_preview_and_offer(language):
    page = ROOT / "Hush" / language / "index.html"
    html = page.read_text(encoding="utf-8")
    assert html.count('class="btn main"') == 2
    routes = re.findall(r'<a class="btn main" href="([^"]+)" data-launch="([^"]+)">([^<]+)</a>', html)
    assert len(routes) == 2 and routes[0] == routes[1]
    assert routes[0][0] == STORE and routes[0][1] != routes[0][2]
    assert "Hush Supporter" in html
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
