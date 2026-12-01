"""
Verificador automático de atualizações via GitHub Releases (100% stdlib, sem dependências).

- Timeout curto (4s) em thread background: nunca trava a abertura do app.
- Em PCs corporativos com GitHub bloqueado ou sem internet, falha 100% em silêncio no modo automático.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Optional
import urllib.request


APP_VERSION = "3.4.0"
GITHUB_REPO = "luanwsantos97/mic-booster-pro"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"


@dataclass
class UpdateInfo:
    latest_version: str
    release_url: str
    download_url: str
    title: str


def _parse_version(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver or "")
    return tuple(int(n) for n in nums[:3]) if nums else (0, 0, 0)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    return _parse_version(latest) > _parse_version(current)


def check_for_update(timeout: float = 4.0) -> tuple[str, Optional[UpdateInfo]]:
    """
    Consulta a última Release no GitHub.
    Retorna:
      ("update_available", UpdateInfo) -> existe versão mais nova
      ("up_to_date", None)             -> já está na última versão
      ("unreachable", None)            -> sem internet ou GitHub bloqueado por proxy
    """
    req = urllib.request.Request(
        RELEASES_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"MicBoosterPro/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return "unreachable", None
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return "unreachable", None

    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return "unreachable", None

    latest_clean = tag.lstrip("vV")
    if not is_newer_version(latest_clean, APP_VERSION):
        return "up_to_date", None

    release_url = str(data.get("html_url") or RELEASES_PAGE_URL)
    download_url = release_url
    for asset in data.get("assets", []):
        name = str(asset.get("name") or "").lower()
        if name.endswith(".zip"):
            download_url = str(asset.get("browser_download_url") or release_url)
            break

    return "update_available", UpdateInfo(
        latest_version=latest_clean,
        release_url=release_url,
        download_url=download_url,
        title=str(data.get("name") or f"v{latest_clean}"),
    )
