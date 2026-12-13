"""Authenticated portal workspace for the two independently operated data sources."""

from portal_theme import apply_theme


SOURCES = {
    "xiyou": ("西柚关键词", "http://127.0.0.1:5004/"),
    "sorftime": ("Sorftime API", "http://127.0.0.1:5005/reference/"),
}


def render_source(provider: str, *, local: bool) -> str:
    name, local_url = SOURCES[provider]
    links = "".join(
        f'<a href="../{key}/"' + (' aria-current="page"' if key == provider else '') + f'>{label}</a>'
        for key, (label, _) in SOURCES.items()
    )
    return apply_theme(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} | 第三方数据源</title>__THEME_INIT____THEME_CSS__
<style>
* {{box-sizing:border-box}} body {{margin:0;height:100vh;height:100dvh;display:flex;flex-direction:column;
font:14px/1.4 system-ui,sans-serif;color:var(--text);background:var(--page-bg)}}
header {{padding:6px 16px;
border-bottom:1px solid var(--border);background:var(--surface)}}
nav {{display:flex;gap:4px}}
nav a {{padding:7px 10px;color:var(--muted);text-decoration:none;border-bottom:2px solid transparent}}
nav a[aria-current] {{color:var(--blue);border-color:var(--blue);font-weight:650}}
a:hover {{color:var(--heading)}} a:focus-visible {{outline:2px solid var(--blue)}}
iframe {{display:block;flex:1;width:100%;min-height:0;border:0}}
</style></head>
<body><header><nav aria-label="第三方数据源">{links}</nav></header>
<iframe title="{name}" data-src="{local_url if local else 'view/'}"></iframe>
<script>
const frame = document.querySelector('iframe');
frame.src = frame.dataset.src + location.search + location.hash;
</script></body></html>""")
