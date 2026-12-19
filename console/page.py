"""HTML template renderer for the console plugin."""
from __future__ import annotations

from html import escape
from pathlib import Path

_TEMPLATE_PATH = Path(__file__).resolve().with_name("static") / "index.html"
_STATIC_DIR = _TEMPLATE_PATH.parent


def _asset_version(filename: str) -> int:
    try:
        return int((_STATIC_DIR / filename).stat().st_mtime)
    except OSError:
        return 0


def render_console_page(username: str, *, is_admin: bool) -> str:
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    role_label = "管理员" if is_admin else "运营"
    css_v = _asset_version("console.css")
    js_v = _asset_version("console.js")
    inv_css_v = _asset_version("inventory.css")
    carriers_css_v = _asset_version("carriers.css")
    inv_js_v = _asset_version("inventory.js")
    carriers_js_v = _asset_version("carriers.js")
    launch_css_v = _asset_version("launch.css")
    launch_js_v = _asset_version("launch.js")
    ads_css_v = _asset_version("ads.css")
    ads_js_v = _asset_version("ads.js")
    ffc_css_v = _asset_version("ffc.css")
    ffc_js_v = _asset_version("ffc.js")
    ads_tools_css_v = _asset_version("ads_tools.css")
    ads_tools_js_v = _asset_version("ads_tools.js")
    promo_css_v = _asset_version("promotions.css")
    promo_catalog_js_v = _asset_version("promotions_catalog.js")
    promo_js_v = _asset_version("promotions.js")
    settings_css_v = _asset_version("settings.css")
    settings_js_v = _asset_version("settings.js")
    cat_js_v = _asset_version("catalog.js")
    return (
        template.replace("<!--scheduler-link-->", '<a class="nav-btn" href="../scheduler/">调度中心</a>' if is_admin else "")
        .replace('href="static/console.css"', f'href="static/console.css?v={css_v}"')
        .replace('src="static/console.js"', f'src="static/console.js?v={js_v}"')
        .replace('href="static/inventory.css"', f'href="static/inventory.css?v={inv_css_v}"')
        .replace('href="static/carriers.css"', f'href="static/carriers.css?v={carriers_css_v}"')
        .replace('src="static/inventory.js"', f'src="static/inventory.js?v={inv_js_v}"')
        .replace('src="static/carriers.js"', f'src="static/carriers.js?v={carriers_js_v}"')
        .replace('href="static/launch.css"', f'href="static/launch.css?v={launch_css_v}"')
        .replace('src="static/launch.js"', f'src="static/launch.js?v={launch_js_v}"')
        .replace('href="static/ads.css"', f'href="static/ads.css?v={ads_css_v}"')
        .replace('src="static/ads.js"', f'src="static/ads.js?v={ads_js_v}"')
        .replace('href="static/ffc.css"', f'href="static/ffc.css?v={ffc_css_v}"')
        .replace('src="static/ffc.js"', f'src="static/ffc.js?v={ffc_js_v}"')
        .replace('href="static/ads_tools.css"', f'href="static/ads_tools.css?v={ads_tools_css_v}"')
        .replace('src="static/ads_tools.js"', f'src="static/ads_tools.js?v={ads_tools_js_v}"')
        .replace('href="static/promotions.css"', f'href="static/promotions.css?v={promo_css_v}"')
        .replace('src="static/promotions_catalog.js"', f'src="static/promotions_catalog.js?v={promo_catalog_js_v}"')
        .replace('src="static/promotions.js"', f'src="static/promotions.js?v={promo_js_v}"')
        .replace('href="static/settings.css"', f'href="static/settings.css?v={settings_css_v}"')
        .replace('src="static/settings.js"', f'src="static/settings.js?v={settings_js_v}"')
        .replace('src="static/catalog.js"', f'src="static/catalog.js?v={cat_js_v}"')
        .replace("__CURRENT_USERNAME__", escape(username, quote=True))
        .replace("__ACCOUNT_ROLE__", role_label)
    )
