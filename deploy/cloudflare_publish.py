"""Configure only MyMoney's new tunnel and www DNS. Credentials stay in server-only files.

Run prepare, start the connector, then publish. Refuse existing unrelated DNS/tunnels.
"""

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = "www.utosoftware.com"
ZONE = "utosoftware.com"
NAME = "mymoney-demo"
BASE = "https://api.cloudflare.com/client/v4"
ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "runtime/cloudflare-state.json"
TOKEN = Path.home() / ".config/mymoney/cloudflare-api-token"
CONNECTOR_TOKEN = ROOT / "secrets/tunnel-token"


def write_private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(value)


def api(method, path, token, payload=None):
    request = urllib.request.Request(
        BASE + path,
        method=method,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(
            f"Cloudflare API returned HTTP {error.code}; token permissions must be checked."
        ) from None
    if not body.get("success"):
        codes = [item.get("code") for item in body.get("errors", [])]
        raise RuntimeError(f"Cloudflare API failed, error codes: {codes}")
    return body["result"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("prepare", "publish"))
    args = parser.parse_args()
    if not TOKEN.is_file():
        raise RuntimeError("Management token file is not ready.")
    if TOKEN.stat().st_mode & 0o077:
        raise RuntimeError("Management token file must be readable only by its owner (chmod 600).")
    token = TOKEN.read_text().strip()
    if not token or any(ch.isspace() for ch in token):
        raise RuntimeError("Token file is empty or contains whitespace.")
    zones = api("GET", "/zones?" + urllib.parse.urlencode({"name": ZONE, "status": "active"}), token)
    if len(zones) != 1:
        raise RuntimeError("Exactly one active authorized zone is required.")
    zone = zones[0]
    account, zone_id = zone["account"]["id"], zone["id"]
    records = api("GET", f"/zones/{zone_id}/dns_records?" + urllib.parse.urlencode({"name": HOST}), token)
    state = json.loads(STATE.read_text()) if STATE.exists() else None
    if state and (state["hostname"] != HOST or state["account_id"] != account or state["zone_id"] != zone_id):
        raise RuntimeError("Existing deployment state points to a different resource.")
    if records and (
        not state
        or any(
            r["type"] != "CNAME" or r.get("content") != state["tunnel_id"] + ".cfargotunnel.com"
            for r in records
        )
    ):
        raise RuntimeError("Existing www DNS is unrelated. Refusing to overwrite it.")
    if args.stage == "prepare":
        if state is None:
            tunnels = api(
                "GET",
                f"/accounts/{account}/cfd_tunnel?"
                + urllib.parse.urlencode({"name": NAME, "is_deleted": "false"}),
                token,
            )
            if any(t["name"] == NAME for t in tunnels):
                raise RuntimeError("A tunnel with this name already exists without our deployment state.")
            tunnel = api(
                "POST", f"/accounts/{account}/cfd_tunnel", token, {"name": NAME, "config_src": "cloudflare"}
            )
            state = {"hostname": HOST, "account_id": account, "zone_id": zone_id, "tunnel_id": tunnel["id"]}
            write_private(STATE, json.dumps(state, indent=2) + "\n")
        tunnel_id = state["tunnel_id"]
        api(
            "PUT",
            f"/accounts/{account}/cfd_tunnel/{tunnel_id}/configurations",
            token,
            {
                "config": {
                    "ingress": [
                        {
                            "hostname": HOST,
                            "service": "http://app:8765",
                            "originRequest": {"httpHostHeader": HOST},
                        },
                        {"service": "http_status:404"},
                    ]
                }
            },
        )
        connector_token = api("GET", f"/accounts/{account}/cfd_tunnel/{tunnel_id}/token", token)
        write_private(CONNECTOR_TOKEN, connector_token)
        print(json.dumps({"stage": "prepared", "hostname": HOST, "dns_changed": False}))
    else:
        if not state:
            raise RuntimeError("Run prepare first.")
        tunnel = api("GET", f"/accounts/{account}/cfd_tunnel/{state['tunnel_id']}", token)
        if tunnel.get("status") != "healthy":
            raise RuntimeError("Tunnel is not healthy. DNS will not be changed.")
        if not records:
            record = api(
                "POST",
                f"/zones/{zone_id}/dns_records",
                token,
                {
                    "type": "CNAME",
                    "name": HOST,
                    "content": state["tunnel_id"] + ".cfargotunnel.com",
                    "proxied": True,
                    "ttl": 1,
                    "comment": "MyMoney synthetic public demo",
                },
            )
            state["dns_record_id"] = record["id"]
            write_private(STATE, json.dumps(state, indent=2) + "\n")
        print(json.dumps({"stage": "published", "hostname": HOST}))


if __name__ == "__main__":
    main()
