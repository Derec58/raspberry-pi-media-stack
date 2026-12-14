"""Where this install lives: repo, container configs, media drive, app ports.

Every script imports its paths from here instead of hardcoding them, so the repo
works from any clone location. Overrides, all optional:

    MEDIA_STACK_DIR   repo root           (default: the folder above scripts/)
    MEDIA_ROOT        media drive mount   (default: /mnt/jellyfin, as in docker-compose.yml)
    RADARR_PORT / SONARR_PORT / PROWLARR_PORT

The scripts run with `python3 -I` from systemd, which ignores PYTHONPATH, so each
one puts its own folder on sys.path before importing this.
"""
import os
import subprocess
from pathlib import Path

REPO = Path(os.environ.get("MEDIA_STACK_DIR") or Path(__file__).resolve().parents[1])
SCRIPTS = Path(__file__).resolve().parent
CONFIG = REPO / "config"

# The drive is mounted here on the host and at /data inside the containers.
MEDIA_ROOT = os.environ.get("MEDIA_ROOT", "/mnt/jellyfin").rstrip("/")
CONTAINER_ROOT = "/data"
LIBRARIES = [f"{MEDIA_ROOT}/Movies", f"{MEDIA_ROOT}/Anime", f"{MEDIA_ROOT}/TV Shows"]

PORTS = {
    "radarr": int(os.environ.get("RADARR_PORT", 7878)),
    "sonarr": int(os.environ.get("SONARR_PORT", 8989)),
    "prowlarr": int(os.environ.get("PROWLARR_PORT", 9696)),
}

_keys = {}


def api_key(app):
    """The app's API key, read from its config.xml (sudo if the file is root-owned)."""
    if app not in _keys:
        path = CONFIG / app / "config.xml"
        try:
            txt = path.read_text()
        except PermissionError:
            txt = subprocess.run(["sudo", "cat", str(path)], capture_output=True,
                                 text=True, check=True).stdout
        _keys[app] = txt.split("<ApiKey>")[1].split("</ApiKey>")[0].strip()
    return _keys[app]
