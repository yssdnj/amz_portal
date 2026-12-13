from pathlib import Path

import portal
from third_party_page import SOURCES


def test_business_ports_match_cards_and_gateway():
    services = ("ads", "toolkit", "products", "xiyou", "sorftime", "selection",
                "amazon_official_sp", "amazon_official_ads", "tiktok")
    assert set(services) == set(portal.SERVICES)
    root = Path(portal.__file__).parent
    configs = [(root / name).read_text(encoding="utf-8")
               for name in ("amazon.conf", "nginx.conf")]
    for port, service in enumerate(services, start=5001):
        assert portal.SERVICES[service]["port"] == port
        upstream = f"http://127.0.0.1:{port}/"
        for config in configs:
            assert f"proxy_pass {upstream}" in config
        if service in SOURCES:
            assert SOURCES[service][1].startswith(upstream)
        else:
            assert f'data-local-url="{upstream}' in portal.HTML
