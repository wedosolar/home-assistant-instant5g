"""The pairing link for devices not on Thread yet.

Home Assistant usually has no Bluetooth; the owner's phone or computer does. The
pairing page (Web Bluetooth) writes the Thread network to the device; this
module only builds the link to it, in the page's canonical form:

    https://<pairing page>/?mode=pair#dataset=<hex>[&return=<url-encoded URL>]

The dataset holds the Thread network key: it goes only into the fragment, which
browsers never send to a server, and is never logged or stored here.
"""

from __future__ import annotations

from urllib.parse import quote

from yarl import URL


def normalize_pairing_page(text: str) -> str | None:
    """The page address as https URL without query or fragment; None if unusable.

    https only: Web Bluetooth needs a secure page.
    """
    try:
        url = URL(text.strip())
    except ValueError:
        return None
    if (
        url.scheme != "https"
        or not url.host
        or url.user
        or url.password
        or url.query_string
        or url.fragment
        or "#" in text
    ):
        return None
    # with_path writes the "/" yarl only implies for a bare host.
    return str(url.with_path(url.path))


def build_pairing_link(page: str, dataset_hex: str, return_url: str | None) -> str:
    """Link for a normalised page address; return_url is shown as "back" on the page."""
    link = f"{page}?mode=pair#dataset={dataset_hex}"
    if return_url:
        link += f"&return={quote(return_url, safe='')}"
    return link
