import pytest


@pytest.mark.parametrize("provider", ["xiyou", "sorftime"])
def test_workspace_requires_session(client, provider):
    response = client.get(f"/3rd/{provider}/", follow_redirects=False)
    assert response.status_code == 302
    assert "/login?next=" in response.headers["location"]


@pytest.mark.parametrize("provider", ["xiyou", "sorftime"])
def test_workspace_links_and_frame(authenticated_client, provider):
    page = authenticated_client.get(f"/3rd/{provider}/", headers={"X-Forwarded-Prefix": "/amazon"})
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert f'href="../{provider}/" aria-current="page"' in page.text
    assert 'href="../sorftime/"' in page.text and 'href="../xiyou/"' in page.text
    assert 'data-src="view/"' in page.text
    assert '127.0.0.1' not in page.text


def test_unknown_source_is_not_a_proxy(authenticated_client):
    assert authenticated_client.get("/3rd/other/").status_code == 404
