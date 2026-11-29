"""Static checks in the spirit of Home Assistant's hassfest (not available outside core)."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
PKG = ROOT / "custom_components" / "instant5g"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        keys |= _keys(value, path) if isinstance(value, dict) else {path}
    return keys


def _placeholders(data: dict) -> dict[str, set[str]]:
    return {key: set(re.findall(r"\{(\w+)\}", value)) for key, value in _flatten(data).items()}


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_flatten(value, path))
        else:
            out[path] = value
    return out


def test_en_translation_is_strings_json() -> None:
    assert _load(PKG / "translations" / "en.json") == _load(PKG / "strings.json")


def test_de_has_the_same_keys_and_placeholders() -> None:
    en = _load(PKG / "strings.json")
    de = _load(PKG / "translations" / "de.json")
    assert _keys(de) == _keys(en)
    assert _placeholders(de) == _placeholders(en)


def test_every_entity_translation_key_has_a_name() -> None:
    strings = _load(PKG / "strings.json")["entity"]
    source = (PKG / "sensor.py").read_text() + (PKG / "binary_sensor.py").read_text()
    pattern = r'(?:translation_key\s*=\s*|_(?:power|energy|electric)\(\s*)"(\w+)"'
    used = set(re.findall(pattern, source))
    defined = set(strings["sensor"]) | set(strings["binary_sensor"])
    assert used == defined


def test_manifest() -> None:
    manifest = _load(PKG / "manifest.json")
    assert manifest["domain"] == "instant5g"
    assert manifest["name"] == "WeDoSolar Instant 5G"
    assert manifest["iot_class"] == "local_push"
    assert manifest["integration_type"] == "device"
    assert manifest["config_flow"] is True
    assert manifest["version"] == "0.2.3"
    assert manifest["codeowners"] == ["@wedosolar"]
    assert manifest["documentation"] == "https://github.com/wedosolar/home-assistant-instant5g"
    assert manifest["issue_tracker"].startswith(manifest["documentation"])
    assert manifest["zeroconf"] == [{"type": "_mbap._tcp.local.", "name": "wds-*"}]
    # hassfest: domain and name first, then sorted keys.
    keys = list(manifest)
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])


def test_hacs() -> None:
    hacs = _load(ROOT / "hacs.json")
    assert hacs["name"] == "WeDoSolar Instant 5G"


def test_only_wedosolar_branding() -> None:
    forbidden = re.compile(r"solar\s*matrix|solarmx", re.IGNORECASE)
    files = [
        p
        for p in ROOT.rglob("*")
        if p.is_file()
        and not any(
            part in {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
            for part in p.parts
        )
        and p.name != "test_static.py"
    ]
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not forbidden.search(text), path


def test_every_enum_option_is_translated() -> None:
    from custom_components.instant5g.sensor import SENSORS

    for lang in ("en", "de"):
        strings = _load(PKG / "translations" / f"{lang}.json")["entity"]["sensor"]
        for description in SENSORS:
            if description.options is None:
                continue
            states = strings[description.key]["state"]
            assert set(states) == set(description.options), (lang, description.key)


def test_no_options_strings() -> None:
    for path in [PKG / "strings.json", *(PKG / "translations").glob("*.json")]:
        assert "options" not in _load(path), path


def test_setup_page_link() -> None:
    from custom_components.instant5g.const import SETUP_PAGE_URL

    assert SETUP_PAGE_URL == "https://www.wedosolar.com/en/#update"
    from custom_components.instant5g.const import SETUP_PAGE_URL_DE, setup_page_url

    assert SETUP_PAGE_URL_DE == "https://www.wedosolar.com/#update"
    assert setup_page_url("de") == SETUP_PAGE_URL_DE
    assert setup_page_url("de-AT") == SETUP_PAGE_URL_DE
    assert setup_page_url("en") == SETUP_PAGE_URL
    assert setup_page_url(None) == SETUP_PAGE_URL
    for lang in ("en", "de"):
        strings = _load(PKG / "translations" / f"{lang}.json")["config"]
        for text in (
            strings["step"]["manual"]["description"],
            strings["error"]["manual_cannot_connect"],
        ):
            # A markdown link whose target is the placeholder, never a raw URL.
            assert "]({setup_page})" in text, (lang, text)


def test_no_raw_urls_in_translations() -> None:
    for path in [PKG / "strings.json", *(PKG / "translations").glob("*.json")]:
        assert not re.search(r"https?://[\w.-]+\.\w", path.read_text(encoding="utf-8")), path


def test_menu_explains_restart_and_discovered() -> None:
    en = _load(PKG / "strings.json")["config"]["step"]["user"]["description"]
    assert "restart" in en.lower()
    assert "Discovered" in en


def _png_size(path: Path) -> tuple[int, int]:
    import struct

    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    assert data[12:16] == b"IHDR", path
    return struct.unpack(">II", data[16:24])


def test_brand_images() -> None:
    # Home Assistant 2026.3+: a custom integration ships its own brand images in brand/;
    # icon 256x256, @2x 512x512 (a missing logo uses the icon, a missing dark_ variant the
    # light one).
    brand = PKG / "brand"
    assert _png_size(brand / "icon.png") == (256, 256)
    assert _png_size(brand / "icon@2x.png") == (512, 512)
    assert {p.name for p in brand.iterdir()} == {"icon.png", "icon@2x.png"}
    for path in brand.iterdir():
        assert path.stat().st_size < 20_000, path  # web-sized, no metadata bloat
