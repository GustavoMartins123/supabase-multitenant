"""Data-plane geographic evaluation and single-use admission accounting."""

from collections import OrderedDict
from contextvars import ContextVar
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import time
import urllib.parse

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from access_policy import AccessPolicy, COUNTRY_CODES, canonical_ip, parse_policy

RATE_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return {-1,0} end
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2])/1000000
local proposed = {}
local wait = 0
for i=2,#KEYS do
  local rate = tonumber(ARGV[2+(i-2)*3])
  local capacity = tonumber(ARGV[3+(i-2)*3])
  local lifetime = tonumber(ARGV[4+(i-2)*3])
  local state = redis.call('HMGET',KEYS[i],'tokens','time','rate','capacity')
  local tokens = capacity
  if state[1] then tokens = math.min(capacity, tonumber(state[4]), tonumber(state[1]) + math.max(0,now-tonumber(state[2]))*tonumber(state[3])) end
  proposed[i] = {tokens, rate, capacity, lifetime}
  if tokens < 1 then wait = math.max(wait, math.ceil((1-tokens)/rate)) end
end
if wait > 0 then return {0,wait} end
for i=2,#KEYS do
  redis.call('HSET',KEYS[i],'tokens',proposed[i][1]-1,'time',now,'rate',proposed[i][2],'capacity',proposed[i][3])
  redis.call('EXPIRE',KEYS[i],proposed[i][4])
end
return {1,0}
"""

REDEEM_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return {-1, ''} end
local ticket = redis.call('GETDEL', KEYS[2])
if not ticket then return {0, ''} end
return {1, ticket}
"""

TICKET_TTL_SECONDS = 10
_current_networks: ContextVar[dict[int, tuple] | None] = ContextVar(
    "admission_current_networks", default=None
)

logger = logging.getLogger("key_authorizer.admission")

_ADMIN_POLICY = AccessPolicy(
    geo_mode="unrestricted",
    allowed_countries=None,
    allowed_networks=[],
    rate_limit={"requests_per_second": 20, "burst": 40},
    request_quota=None,
)


def _read_positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < 1:
        raise RuntimeError(f"{name} must be at least 1")
    return value


def _discovery_policy(rps_env: str, burst_env: str, default_rps: int, default_burst: int) -> AccessPolicy:
    return AccessPolicy(
        geo_mode="unrestricted",
        allowed_countries=None,
        allowed_networks=[],
        rate_limit={
            "requests_per_second": _read_positive_int_env(rps_env, default_rps),
            "burst": _read_positive_int_env(burst_env, default_burst),
        },
        request_quota=None,
    )


def _discovery_client_bucket(address) -> str:
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


class AdmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_ref: str
    gateway_token: str
    uri: str = Field(min_length=1, max_length=32768)
    method: str = Field(min_length=3, max_length=12)
    client_ip: str
    api_key: str = Field(max_length=512)
    authorization: str = Field(max_length=8192)


def route(uri: str, public_ref: str | None):
    parts = urllib.parse.urlsplit(uri)
    if not uri.startswith("/") or parts.scheme or parts.netloc or parts.fragment:
        raise HTTPException(403, "Invalid admission URI")
    path = parts.path
    if public_ref is None:
        ref = path.removeprefix("/config/")
        if (
            path != "/config/" + ref
            or len(ref) != 20
            or not ref.isascii()
            or not ref.isalpha()
            or not ref.islower()
            or parts.query
        ):
            raise HTTPException(400, "Invalid configuration reference")
        return "discovery", True, "", parts
    prefix = "/" + public_ref
    if not path.startswith(prefix + "/"):
        raise HTTPException(403, "Project URL mismatch")
    path = path[len(prefix) :]
    decoded = urllib.parse.unquote(path)
    if (
        "\\" in decoded
        or "//" in path
        or "//" in decoded
        or any(p in {".", ".."} for p in decoded.split("/"))
    ):
        raise HTTPException(400, "Non-canonical project path")
    if path == "/realtime/v1/api/broadcast":
        return "realtime", False, "", parts
    for prefix, service in (
        ("/auth/v1/", "auth"),
        ("/rest/v1/", "rest"),
        ("/graphql/v1", "graphql"),
        ("/storage/v1/", "storage"),
        ("/vector/", "storage"),
        ("/functions/v1/", "functions"),
        ("/realtime/v1/websocket", "realtime"),
    ):
        if path.startswith(prefix):
            missing = (service == "storage" and not path.startswith("/vector/")) or path in {
                "/auth/v1/verify",
                "/auth/v1/callback",
                "/auth/v1/authorize",
            }
            return service, missing, "service_role" if path == "/rest/v1/" else "", parts
    if path in {
        "/recovery.html",
        "/invite.html",
        "/magiclink.html",
        "/confirmation.html",
        "/email_change.html",
        "/verify-success.html",
        "/verify-success.html/",
        "/verify-success.js",
        "/verify-success.html/verify-success.js",
    } or re.fullmatch(
        r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:html|js|css|png|jpg|jpeg|gif|svg|webp|ico|woff2?)",
        path,
    ):
        return "auth", True, "", parts
    raise HTTPException(404, "Project route not found")


def query_key(query):
    values = urllib.parse.parse_qs(query, keep_blank_values=True)
    return values["apikey"][0] if "apikey" in values and len(values["apikey"]) == 1 else ""


def ticket_binding(body, project_id, key_id):
    return {
        "project": str(project_id),
        "key": key_id,
        "credential": hashlib.sha256(body.api_key.encode()).hexdigest(),
        "method": body.method,
        "uri": hashlib.sha256(body.uri.encode()).hexdigest(),
    }


def _bucket_lifetime(rate_limit) -> int:
    return max(5, math.ceil(rate_limit.burst / rate_limit.requests_per_second) * 2)


class AdmissionEngine:
    def __init__(self, pool, redis, admin_cidrs):
        self.pool, self.redis = pool, redis
        self.admin_networks = [ipaddress.ip_network(v, strict=True) for v in admin_cidrs.split(",")]
        if not self.admin_networks or any(
            n.prefixlen == 0
            or (isinstance(n, ipaddress.IPv6Network) and n.network_address.ipv4_mapped)
            for n in self.admin_networks
        ):
            raise RuntimeError("Explicit administrative origins are required")
        self.http = httpx.AsyncClient(
            timeout=2,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=None, keepalive_expiry=60),
        )
        self.epoch = None
        self._discovery_client_policy = _discovery_policy(
            "ACCESS_DISCOVERY_CLIENT_RPS",
            "ACCESS_DISCOVERY_CLIENT_BURST",
            10,
            20,
        )
        self._discovery_project_policy = _discovery_policy(
            "ACCESS_DISCOVERY_PROJECT_RPS",
            "ACCESS_DISCOVERY_PROJECT_BURST",
            100,
            200,
        )
        self._discovery_global_policy = _discovery_policy(
            "ACCESS_DISCOVERY_GLOBAL_RPS",
            "ACCESS_DISCOVERY_GLOBAL_BURST",
            1000,
            2000,
        )
        self._policy_cache: OrderedDict[
            tuple[str, object], tuple[int, object, AccessPolicy, tuple, float]
        ] = OrderedDict()

    async def startup(self):
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(739115992)")
                row = await conn.fetchrow(
                    "SELECT epoch,initialized FROM access_rate_epoch WHERE singleton"
                )
                if row is None:
                    raise RuntimeError("Missing access-rate epoch")
                self.epoch = str(row["epoch"])
                stored = await self.redis.get("access:epoch")
                if not row["initialized"]:
                    if stored is None and await self.redis.dbsize() != 0:
                        raise RuntimeError(
                            "Traffic initialization requires an empty Redis database"
                        )
                    if stored is not None and stored != self.epoch:
                        raise RuntimeError("Traffic Redis belongs to another epoch")
                    await self.redis.set("access:epoch", self.epoch, nx=True)
                    await conn.execute("SELECT initialize_access_rate_epoch()")
                elif stored != self.epoch:
                    previous_epoch = row["epoch"]
                    new_epoch = await conn.fetchval(
                        "SELECT reconcile_access_rate_epoch($1)",
                        previous_epoch,
                    )
                    if new_epoch is None:
                        raise RuntimeError("Failed to reconcile access-rate epoch")
                    new_epoch_str = str(new_epoch)
                    await self.redis.set("access:epoch", new_epoch_str)
                    self.epoch = new_epoch_str
                    reason = "epoch_missing" if stored is None else "epoch_mismatch"
                    logger.warning(
                        json.dumps(
                            {
                                "event": "access_rate_epoch_reconciled",
                                "reason": reason,
                                "previous_epoch": str(previous_epoch),
                                "stored_epoch": stored,
                                "new_epoch": new_epoch_str,
                            },
                            sort_keys=True,
                        )
                    )

    async def country(self, ip):
        response = await self.http.get("http://geoip-api:8000/v1/ip/country/" + ip)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise HTTPException(503, "Geographic evaluation unavailable")
        country = response.text
        if country not in COUNTRY_CODES:
            raise HTTPException(503, "Invalid geographic response")
        return country

    def _evict_expired_policies(self, now_mono: float) -> None:
        while self._policy_cache:
            oldest_key, oldest_entry = next(iter(self._policy_cache.items()))
            if now_mono - oldest_entry[4] >= TICKET_TTL_SECONDS:
                del self._policy_cache[oldest_key]
            else:
                break

    def _parse_policy_cached(self, scope: str, scope_id, raw, revision: int) -> tuple[AccessPolicy, tuple]:
        now_mono = time.monotonic()
        self._evict_expired_policies(now_mono)
        cache_key = (scope, scope_id)
        cached = self._policy_cache.get(cache_key)
        if cached is not None and cached[0] == revision and cached[1] == raw:
            self._policy_cache[cache_key] = (cached[0], cached[1], cached[2], cached[3], now_mono)
            self._policy_cache.move_to_end(cache_key)
            return cached[2], cached[3]
        policy = parse_policy(raw, scope)
        networks = tuple(ipaddress.ip_network(v, strict=True) for v in policy.allowed_networks)
        self._policy_cache[cache_key] = (revision, raw, policy, networks, now_mono)
        self._policy_cache.move_to_end(cache_key)
        return policy, networks

    async def geographic(self, policies, ip):
        address = canonical_ip(ip)
        compiled = _current_networks.get()
        required = []
        for policy in policies:
            if policy.geo_mode != "restrict":
                continue
            networks = compiled.get(id(policy)) if compiled is not None else None
            if networks is None:
                networks = tuple(
                    ipaddress.ip_network(v, strict=True) for v in policy.allowed_networks
                )
            if not any(address in net for net in networks):
                required.append(policy)
        if not required:
            return
        if any(not p.allowed_countries for p in required):
            raise HTTPException(403, "Geographic access denied")
        country = await self.country(str(address))
        if any(not p.allows_country(country) for p in required):
            raise HTTPException(403, "Geographic access denied")

    async def _policies_with_networks(self, conn, project_id, slot_id):
        if slot_id:
            row = await conn.fetchrow(
                """SELECT p.policy AS project_policy, p.revision AS project_revision,
                          s.policy AS slot_policy, s.revision AS slot_revision
                   FROM project_access_policies p
                   LEFT JOIN slot_access_policies s ON s.slot_id = $2
                   WHERE p.project_id = $1""",
                project_id,
                slot_id,
            )
            if row is None:
                self._policy_cache.pop(("project", project_id), None)
                self._policy_cache.pop(("slot", slot_id), None)
                raise HTTPException(503, "Access policy unavailable")
            if row["slot_policy"] is None:
                self._policy_cache.pop(("slot", slot_id), None)
                raise HTTPException(503, "Access policy unavailable")
            project_policy, project_nets = self._parse_policy_cached(
                "project", project_id, row["project_policy"], row["project_revision"]
            )
            slot_policy, slot_nets = self._parse_policy_cached(
                "slot", slot_id, row["slot_policy"], row["slot_revision"]
            )
            return (
                [project_policy, slot_policy],
                [row["project_revision"], row["slot_revision"]],
                [project_nets, slot_nets],
            )
        row = await conn.fetchrow(
            "SELECT policy,revision FROM project_access_policies WHERE project_id=$1", project_id
        )
        if row is None:
            self._policy_cache.pop(("project", project_id), None)
            raise HTTPException(503, "Access policy unavailable")
        project_policy, project_nets = self._parse_policy_cached(
            "project", project_id, row["policy"], row["revision"]
        )
        return [project_policy], [row["revision"]], [project_nets]

    async def policies(self, conn, project_id, slot_id):
        policies, revisions, _ = await self._policies_with_networks(conn, project_id, slot_id)
        return policies, revisions

    async def rate(self, scopes, policies):
        keys, args = ["access:epoch"], [self.epoch]
        for scope, policy in zip(scopes, policies, strict=True):
            if policy.rate_limit:
                keys.append("access:rate:" + scope)
                args.extend(
                    [
                        policy.rate_limit.requests_per_second,
                        policy.rate_limit.burst,
                        _bucket_lifetime(policy.rate_limit),
                    ]
                )
        result, wait = await self.redis.eval(RATE_SCRIPT, len(keys), *keys, *args)
        if result == -1:
            raise HTTPException(503, "Traffic counter epoch unavailable")
        if result == 0:
            raise HTTPException(429, "Request rate exhausted", headers={"Retry-After": str(wait)})

    async def issue(self, body, identity, project, service, discovery=False, *, prefetched_policies=None):
        slot_id = identity["slot_id"] if identity else None
        admin = bool(identity and identity["administrative"])
        address = canonical_ip(body.client_ip)
        ip = str(address)
        if prefetched_policies is not None:
            if len(prefetched_policies) == 3:
                policies, revisions, networks = prefetched_policies
            else:
                policies, revisions = prefetched_policies
                networks = None
        else:
            async with self.pool.acquire() as conn:
                policies, revisions, networks = await self._policies_with_networks(
                    conn, project["id"], slot_id
                )
        if admin:
            if not any(address in net for net in self.admin_networks):
                raise HTTPException(403, "Administrative transport origin denied")
            policies = [_ADMIN_POLICY]
            scopes = [str(project["id"]) + ":admin"]
        elif discovery:
            await self._call_geographic(policies, ip, networks)
            client_bucket = _discovery_client_bucket(address)
            policies = [
                self._discovery_global_policy,
                self._discovery_project_policy,
                self._discovery_client_policy,
            ]
            scopes = [
                "discovery:global",
                "discovery:project:" + str(project["id"]),
                "discovery:" + hashlib.sha256(client_bucket.encode()).hexdigest(),
            ]
        else:
            await self._call_geographic(policies, ip, networks)
            scopes = [str(project["id"]) + ":project"] + (
                [str(project["id"]) + ":" + str(slot_id)] if slot_id else []
            )
        await self.rate(scopes, policies)
        if not discovery:
            async with self.pool.acquire() as conn:
                wait = await conn.fetchval(
                    "SELECT consume_access_quota($1,$2,$3)", project["id"], slot_id, admin
                )
            if wait:
                raise HTTPException(
                    429, "Request quota exhausted", headers={"Retry-After": str(wait)}
                )
        key_id = str(identity["id"]) if identity else None
        ticket = secrets.token_urlsafe(32)
        value = ticket_binding(body, project["id"], key_id)
        value.update(
            {
                "slot": str(slot_id) if slot_id else None,
                "revisions": revisions,
                "service": service,
                "client_ip": ip,
                "administrative": admin,
                "epoch": self.epoch,
            }
        )
        if not await self.redis.set(
            "access:ticket:" + ticket, json.dumps(value), ex=TICKET_TTL_SECONDS, nx=True
        ):
            raise HTTPException(503, "Admission ticket unavailable")
        return ticket

    async def _call_geographic(self, policies, ip, networks):
        if networks is None:
            await self.geographic(policies, ip)
            return
        token = _current_networks.set(
            {id(policy): compiled for policy, compiled in zip(policies, networks, strict=True)}
        )
        try:
            await self.geographic(policies, ip)
        finally:
            _current_networks.reset(token)

    async def redeem(self, ticket, body, project, identity, revisions):
        if len(ticket) != 43 or any(
            c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
            for c in ticket
        ):
            raise HTTPException(403, "Admission ticket required")
        status, raw = await self.redis.eval(
            REDEEM_SCRIPT, 2, "access:epoch", "access:ticket:" + ticket, self.epoch
        )
        if status == -1:
            raise HTTPException(503, "Traffic counter epoch unavailable")
        if status == 0 or not raw:
            raise HTTPException(403, "Admission ticket expired or already used")
        value = json.loads(raw)
        expected = ticket_binding(body, project["id"], str(identity["id"]) if identity else None)
        if any(value[k] != v for k, v in expected.items()) or value["epoch"] != self.epoch:
            raise HTTPException(403, "Admission binding mismatch")
        if value["revisions"] != revisions:
            raise HTTPException(403, "Access policy changed after admission")
