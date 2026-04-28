"""Idempotent Zabbix bootstrapper.

Runs once on every `docker compose up -d`; safe to re-run because every step
either looks up the existing entity by name or upserts. The goal is to make
the Zabbix UI usable for the demo without any clicking:

    1. Wait for the API to be reachable (up to ~3 minutes — first boot
       initialises the Postgres schema, which is slow).
    2. Authenticate as the default Admin user.
    3. Ensure a host group "Alert-Fin Demo" exists.
    4. Create / update the "Alert-Fin Webhook" media type that POSTs to
       the ingest service. JSON definition lives in /config/webhook-media.json.
    5. Attach this media type to the Admin user (so the action below has
       a recipient).
    6. Create / update each demo host (from /config/hosts.json) with two
       items per host: an HTTP-agent check on /healthz, and a master
       agent.ping. Trigger fires when the healthz check returns non-200
       three times in a row (≈90s).
    7. Create / update an action "Alert-Fin send to ingest" on trigger
       events with severity ≥ Warning that sends via the webhook media.

After this, stopping payment-service triggers a webhook to ingest within
~1.5 minutes; you can verify with `make psql -> SELECT * FROM incidents
WHERE source='zabbix' ORDER BY id DESC;`.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Iterable

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("zabbix-config")

ZABBIX_URL = os.environ.get("ZABBIX_URL", "http://zabbix-server:8080/api_jsonrpc.php")
ZABBIX_USER = os.environ.get("ZABBIX_USER", "Admin")
ZABBIX_PASSWORD = os.environ.get("ZABBIX_PASSWORD", "zabbix")
CONFIG_DIR = Path(os.environ.get("CONFIG_DIR", "/config"))

# Wait up to 5 minutes total for the API to come up.
MAX_WAIT_SECONDS = int(os.environ.get("MAX_WAIT_SECONDS", "300"))
WAIT_INTERVAL_SECONDS = 5


# --- low-level RPC ---------------------------------------------------------

class ZabbixError(RuntimeError):
    pass


class ZabbixClient:
    def __init__(self, url: str) -> None:
        self.url = url
        self.token: str | None = None
        self._req_id = 0
        self.session = requests.Session()

    def call(self, method: str, params: Any) -> Any:
        self._req_id += 1
        body = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "id": self._req_id,
        }
        # Auth header is not used by user.login; everything else needs it.
        headers = {"Content-Type": "application/json-rpc"}
        if self.token and method != "user.login":
            headers["Authorization"] = f"Bearer {self.token}"
        resp = self.session.post(self.url, json=body, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            err = data["error"]
            raise ZabbixError(f"{method} -> {err.get('message')} / {err.get('data')}")
        return data["result"]

    def login(self, user: str, password: str) -> None:
        # Zabbix 6.4+ accepts {username, password}; older versions used `user`.
        # We try the new shape first, fall back if the server insists on the old one.
        try:
            self.token = self.call("user.login", {"username": user, "password": password})
        except ZabbixError:
            self.token = self.call("user.login", {"user": user, "password": password})
        log.info("logged in as %s", user)


# --- helpers ---------------------------------------------------------------

def wait_for_api(client: ZabbixClient) -> None:
    deadline = time.time() + MAX_WAIT_SECONDS
    last_err: str | None = None
    while time.time() < deadline:
        try:
            version = client.call("apiinfo.version", {})
            log.info("Zabbix API ready (version=%s)", version)
            return
        except (requests.RequestException, ZabbixError, ValueError) as exc:
            last_err = str(exc)
            log.info("API not ready yet (%s) — retrying in %ds", last_err[:120], WAIT_INTERVAL_SECONDS)
            time.sleep(WAIT_INTERVAL_SECONDS)
    raise RuntimeError(f"Zabbix API not reachable in {MAX_WAIT_SECONDS}s; last error: {last_err}")


def _strip_comments(obj: Any) -> Any:
    """Recursively drop keys starting with '_'. Used so we can keep `_comment` notes
    in the JSON files without confusing the strict Zabbix API."""
    if isinstance(obj, dict):
        return {k: _strip_comments(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [_strip_comments(x) for x in obj]
    return obj


# Zabbix media-type field mappings. The API uses numeric codes for the human
# strings in our JSON config. Defining them here keeps the JSON readable.
MEDIA_TYPE_CODES = {
    "type": {"EMAIL": 0, "SCRIPT": 1, "SMS": 2, "WEBHOOK": 4},
    "process_tags": {"NO": 0, "YES": 1},
    "show_event_menu": {"NO": 0, "YES": 1},
}
RECOVERY_CODES = {
    "OPERATIONS": 0,
    "RECOVERY_OPERATIONS": 1,
    "UPDATE_OPERATIONS": 2,
}
EVENT_SOURCE_CODES = {
    "TRIGGERS": 0,
    "DISCOVERY": 1,
    "AUTOREGISTRATION": 2,
    "INTERNAL": 3,
    "SERVICE": 4,
}


def _encode_media_type(spec: dict[str, Any]) -> dict[str, Any]:
    out = dict(spec)
    out["type"] = MEDIA_TYPE_CODES["type"][out["type"]]
    if "process_tags" in out:
        out["process_tags"] = MEDIA_TYPE_CODES["process_tags"][out["process_tags"]]
    if "show_event_menu" in out:
        out["show_event_menu"] = MEDIA_TYPE_CODES["show_event_menu"][out["show_event_menu"]]
    if "message_templates" in out:
        out["message_templates"] = [
            {
                **m,
                "eventsource": EVENT_SOURCE_CODES[m.pop("event_source")],
                "recovery": RECOVERY_CODES[m["recovery"]],
            }
            for m in out["message_templates"]
        ]
    # Webhook needs status=0 (enabled).
    out.setdefault("status", 0)
    return out


# --- step implementations --------------------------------------------------

def ensure_host_group(client: ZabbixClient, name: str) -> str:
    existing = client.call("hostgroup.get", {"filter": {"name": [name]}, "output": ["groupid"]})
    if existing:
        gid = existing[0]["groupid"]
        log.info("host group %r exists (id=%s)", name, gid)
        return gid
    created = client.call("hostgroup.create", {"name": name})
    gid = created["groupids"][0]
    log.info("host group %r created (id=%s)", name, gid)
    return gid


def ensure_media_type(client: ZabbixClient, spec: dict[str, Any]) -> str:
    name = spec["name"]
    encoded = _encode_media_type(spec)
    existing = client.call(
        "mediatype.get",
        {"filter": {"name": [name]}, "output": ["mediatypeid"]},
    )
    if existing:
        mid = existing[0]["mediatypeid"]
        client.call("mediatype.update", {"mediatypeid": mid, **encoded})
        log.info("media type %r updated (id=%s)", name, mid)
        return mid
    created = client.call("mediatype.create", encoded)
    mid = created["mediatypeids"][0]
    log.info("media type %r created (id=%s)", name, mid)
    return mid


def attach_media_to_admin(client: ZabbixClient, media_type_id: str) -> None:
    """Attach the webhook media to the Admin user so the action has a recipient."""
    users = client.call(
        "user.get",
        {"filter": {"username": ["Admin"]}, "output": ["userid"], "selectMedias": "extend"},
    )
    if not users:
        log.warning("Admin user not found — skipping media attach")
        return
    user = users[0]
    medias = list(user.get("medias") or [])
    # If we already have an entry for this mediatypeid, leave it alone.
    if any(m.get("mediatypeid") == media_type_id for m in medias):
        log.info("Admin already has the webhook media attached")
        return
    medias.append({
        "mediatypeid": media_type_id,
        "sendto": "ingest-webhook",  # opaque label, the script ignores it
        "active": 0,                  # enabled
        "severity": 63,               # all severities
        "period": "1-7,00:00-24:00",
    })
    client.call("user.update", {"userid": user["userid"], "medias": medias})
    log.info("attached webhook media to Admin user")


def ensure_host(client: ZabbixClient, host_group_id: str, spec: dict[str, Any]) -> str:
    """Idempotently create a host with one HTTP-agent item on /healthz + trigger."""
    host = spec["host"]
    visible = spec.get("visible_name", host)
    base_url = spec["base_url"]
    healthz_url = f"{base_url.rstrip('/')}/healthz"

    # The host item we want — HTTP agent on /healthz.
    item_payload = {
        "name": "Healthz status code",
        "key_": f"web.healthz[{host}]",
        "type": 19,                  # HTTP agent
        "value_type": 3,             # unsigned integer
        "url": healthz_url,
        "request_method": 1,         # GET
        "retrieve_mode": 2,          # status code only (no body)
        "delay": "30s",
        "history": "7d",
        "trends": "30d",
        "timeout": "5s",
        "follow_redirects": 1,
    }
    trigger_payload = {
        "description": f"{host} unreachable",
        "expression": f"max(/{host}/web.healthz[{host}],#3)<>200 or nodata(/{host}/web.healthz[{host}],90s)=1",
        "priority": 4,               # High
        "comments": (
            f"Triggered when the last 3 healthz checks against {healthz_url} "
            "did not return 200, or no data has arrived for 90s."
        ),
    }
    tags = spec.get("tags", [])

    # Upsert host
    existing = client.call(
        "host.get",
        {"filter": {"host": [host]}, "output": ["hostid"], "selectInterfaces": ["interfaceid"]},
    )
    if existing:
        host_id = existing[0]["hostid"]
        client.call(
            "host.update",
            {
                "hostid": host_id,
                "name": visible,
                "groups": [{"groupid": host_group_id}],
                "tags": tags,
            },
        )
        log.info("host %r exists (id=%s) — updated metadata", host, host_id)
    else:
        # HTTP-agent items don't actually use the agent interface, but Zabbix
        # still requires every host to have at least one interface defined.
        # We set an unused agent placeholder.
        created = client.call(
            "host.create",
            {
                "host": host,
                "name": visible,
                "groups": [{"groupid": host_group_id}],
                "interfaces": [{
                    "type": 1,           # agent
                    "main": 1,
                    "useip": 0,
                    "ip": "",
                    "dns": host,
                    "port": "10050",
                }],
                "tags": tags,
            },
        )
        host_id = created["hostids"][0]
        log.info("host %r created (id=%s)", host, host_id)

    # Upsert item
    existing_items = client.call(
        "item.get",
        {"hostids": host_id, "filter": {"key_": [item_payload["key_"]]}, "output": ["itemid"]},
    )
    if existing_items:
        item_id = existing_items[0]["itemid"]
        client.call("item.update", {"itemid": item_id, **{k: v for k, v in item_payload.items() if k != "key_"}})
        log.info("  item %s updated (id=%s)", item_payload["key_"], item_id)
    else:
        created = client.call("item.create", {"hostid": host_id, **item_payload})
        log.info("  item %s created (id=%s)", item_payload["key_"], created["itemids"][0])

    # Upsert trigger
    existing_triggers = client.call(
        "trigger.get",
        {
            "host": host,
            "filter": {"description": [trigger_payload["description"]]},
            "output": ["triggerid"],
        },
    )
    if existing_triggers:
        tid = existing_triggers[0]["triggerid"]
        client.call("trigger.update", {"triggerid": tid, **{k: v for k, v in trigger_payload.items() if k != "description"}})
        log.info("  trigger %r updated (id=%s)", trigger_payload["description"], tid)
    else:
        created = client.call("trigger.create", trigger_payload)
        log.info("  trigger %r created (id=%s)", trigger_payload["description"], created["triggerids"][0])

    return host_id


def ensure_action(client: ZabbixClient, media_type_id: str, host_group_id: str) -> str:
    """One catch-all action: any trigger with severity >= Warning -> webhook."""
    name = "Alert-Fin send to ingest"
    existing = client.call(
        "action.get",
        {"filter": {"name": [name]}, "output": ["actionid"]},
    )
    payload: dict[str, Any] = {
        "name": name,
        "eventsource": 0,           # triggers
        "status": 0,                # enabled
        "esc_period": "1h",
        "filter": {
            "evaltype": 0,          # AND
            "conditions": [
                {"conditiontype": 4, "operator": 5, "value": "2"},   # severity >= warning
                {"conditiontype": 0, "operator": 0, "value": host_group_id},  # in our group
            ],
        },
        "operations": [{
            "operationtype": 0,     # send message
            "esc_period": "0",
            "esc_step_from": 1,
            "esc_step_to": 1,
            "evaltype": 0,
            "opmessage": {
                "default_msg": 1,
                "mediatypeid": media_type_id,
            },
            "opmessage_usr": [{"userid": _admin_id(client)}],
        }],
        "recovery_operations": [{
            "operationtype": 11,    # recovery message
            "opmessage": {
                "default_msg": 1,
                "mediatypeid": media_type_id,
            },
        }],
    }
    if existing:
        aid = existing[0]["actionid"]
        client.call("action.update", {"actionid": aid, **payload})
        log.info("action %r updated (id=%s)", name, aid)
        return aid
    created = client.call("action.create", payload)
    aid = created["actionids"][0]
    log.info("action %r created (id=%s)", name, aid)
    return aid


def _admin_id(client: ZabbixClient) -> str:
    res = client.call("user.get", {"filter": {"username": ["Admin"]}, "output": ["userid"]})
    if not res:
        raise RuntimeError("Admin user not found")
    return res[0]["userid"]


# --- main ------------------------------------------------------------------

def load_config(name: str) -> Any:
    path = CONFIG_DIR / name
    return _strip_comments(json.loads(path.read_text(encoding="utf-8")))


def main() -> int:
    log.info("starting Zabbix autoconfigurator (url=%s)", ZABBIX_URL)
    client = ZabbixClient(ZABBIX_URL)

    wait_for_api(client)
    client.login(ZABBIX_USER, ZABBIX_PASSWORD)

    media_spec = load_config("webhook-media.json")
    hosts_spec = load_config("hosts.json")

    media_id = ensure_media_type(client, media_spec)
    attach_media_to_admin(client, media_id)
    group_id = ensure_host_group(client, hosts_spec["host_group"])
    for host in hosts_spec["hosts"]:
        ensure_host(client, group_id, host)
    ensure_action(client, media_id, group_id)

    log.info("Zabbix configuration done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
