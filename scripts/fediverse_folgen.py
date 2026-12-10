"""
fediverse_folgen.py — Der Knall-Account folgt einem Fediverse-Konto.

Gedacht für die Bluesky-Brücke: Folgt Knall @bsky.brid.gy@bsky.brid.gy,
folgt die Brücke zurück (der Dienst nimmt das automatisch an) und reicht
ab dann jeden Post ins Atmosphere-Netz weiter.

Aufruf: python3 scripts/fediverse_folgen.py [@nutzer@server]
        (ohne Angabe: @bsky.brid.gy@bsky.brid.gy)
Umgebung: FEDI_ENDPOINT, FEDI_PRIVATE_KEY (Secrets, wie fediverse.py)
"""
import os
import re
import sys
import tempfile
import uuid

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fediverse import AS, TIMEOUT, zustellen  # noqa: E402
from build_site import safe_url  # noqa: E402

STANDARD = "@bsky.brid.gy@bsky.brid.gy"
HANDLE = re.compile(r"^@?([A-Za-z0-9._~-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})$")


def zerlege(handle):
    m = HANDLE.match(handle.strip())
    if not m:
        raise ValueError(f"Ungültiges Handle: {handle!r}")
    return m.group(1), m.group(2).lower()


def actor_url(user, host):
    r = requests.get(f"https://{host}/.well-known/webfinger",
                     params={"resource": f"acct:{user}@{host}"},
                     headers={"Accept": "application/jrd+json"}, timeout=TIMEOUT)
    r.raise_for_status()
    for link in r.json().get("links", []):
        typ = link.get("type") or ""
        if link.get("rel") == "self" and ("activity+json" in typ or "ld+json" in typ) \
                and safe_url(link.get("href")):
            return link["href"]
    raise RuntimeError("WebFinger liefert keinen ActivityPub-Actor")


def follow_aktivitaet(endpoint, ziel):
    return {
        "@context": "https://www.w3.org/ns/activitystreams",
        "id": f"{endpoint}/follow/{uuid.uuid4()}",
        "type": "Follow",
        "actor": f"{endpoint}/actor",
        "object": ziel,
    }


def main(argv):
    handle = argv[1] if len(argv) > 1 and argv[1].strip() else STANDARD
    endpoint = safe_url(os.environ.get("FEDI_ENDPOINT"))
    key = os.environ.get("FEDI_PRIVATE_KEY", "")
    if not (endpoint and key):
        print("Fediverse: nicht eingerichtet (FEDI_ENDPOINT/FEDI_PRIVATE_KEY fehlen)")
        return 1
    endpoint = endpoint.rstrip("/")
    user, host = zerlege(handle)
    ziel = actor_url(user, host)
    r = requests.get(ziel, headers={"Accept": AS}, timeout=TIMEOUT)
    r.raise_for_status()
    prof = r.json()
    inbox = safe_url(prof.get("inbox"))
    if not inbox or prof.get("id") != ziel:
        raise RuntimeError("Actor-Profil ohne gültige Inbox")
    akt = follow_aktivitaet(endpoint, ziel)
    with tempfile.TemporaryDirectory() as d:
        key_path = os.path.join(d, "key.pem")
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key)
        res = zustellen(key_path, f"{endpoint}/actor#main-key", inbox, akt)
    print(f"Follow an @{user}@{host}: HTTP {res.status_code}")
    return 0 if res.status_code < 300 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
