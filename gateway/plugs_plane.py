"""Plugs: the vendor tools an agent reaches through the `plugs` MCP server this gateway hosts.

A plug is a service connected once for a workspace (its GitHub repository, its Vercel project, its
InsForge backend). The registry on the engine mints and keeps the per-workspace credential; this
module is the tool surface over it: what tools each plug type offers, with the risk of each, and
how one call maps onto the vendor's API. The credential arrives as `fields` resolved by the caller
(app.py, from the org vault) at the moment of the call, is used in process, and is never returned:
every tool answers data, never the token that fetched it.

Tool names are the vendor's own where a vendor MCP server exists (GitHub's, verbatim), so an agent
package written against the vendor's server works unchanged under `github.<name>`. Telem's calls
are forwarded to Telem's own server, which names its tools as the agent sees them. Vercel and
InsForge have no vendor MCP server; their surfaces are the operations a company's agents need with
a project-scoped credential, on routes verified against the live services. Nothing here creates or
deletes the tenancy itself (a repository, a project): that is the provisioner's, and a plug's
credential is scoped so it could not anyway.

Risk hints ride on every tool: `read` answers without changing anything, `write` changes the
company's own resources, `destructive` is hard to undo (a delete, a merge, a push to a shared
branch). They reach the agent as MCP tool annotations and the audit row as a column.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
from urllib.parse import quote, unquote

import httpx

GITHUB_API = "https://api.github.com"
VERCEL_API = "https://api.vercel.com"
TELEM_MCP = "https://mcp.telem.ai/mcp"   # Telem's own MCP server; its tools are forwarded there
CALL_TIMEOUT_S = 60            # one vendor request
DEPLOY_WAIT_S = 120            # how long deploy_from_repo watches a deployment before handing back
DEPLOY_POLL_S = 5
# A tool result goes back to the agent whole: nothing here cuts it.

# Tests set an httpx transport here so every vendor call is exercised and nothing is spent.
transport: httpx.BaseTransport | None = None
# Set by the gateway: a transport whose connections go only to an address it classified in the
# same step, so a vendor address a member typed cannot reach the private network on a shared
# deployment, a redirect included (every connection, redirected or not, goes through it).
checked_transport = None


def _dotted(path: str) -> bool:
    """Whether a path has a "." or ".." part, plain or percent-encoded. Such a part is resolved on the way, so the request
    would ask for something other than what is written."""
    for _ in range(3):
        if any(x in (".", "..") for x in re.split(r"[/\\]", path)):
            return True
        path = unquote(path)
    return False


class _Client(httpx.AsyncClient):
    """The client every plug's requests go through. Paths are checked before use, while they still are as written."""

    def build_request(self, method, url, **kw):
        if _dotted(re.split(r"[?#]", str(url), maxsplit=1)[0]):
            raise PlugToolError("a path must not contain '.' or '..' parts.")
        return super().build_request(method, url, **kw)


def client() -> httpx.AsyncClient:
    t = transport if transport is not None else (checked_transport() if checked_transport else None)
    return _Client(timeout=CALL_TIMEOUT_S, transport=t, follow_redirects=True)


class PlugToolError(RuntimeError):
    """The vendor refused or the arguments do not make a call; the message is for the agent."""


# Set by the gateway to its _error_words. An error whose words go INSIDE a result (not raised, so the call path's
# own cleaning never sees it) is cleaned here, with the plug's own fields as the secrets; unset, only its type is said.
error_words = None


def _words(e: Exception, fields: dict) -> str:
    if error_words is None:
        return type(e).__name__
    return error_words(e, *(str(v) for v in (fields or {}).values() if v))


# ── the registry of tools ─────────────────────────────────────────────────────────────────────
# One plug type answers under its own name; an alias shares another's tools (the OAuth-consent
# GitHub plug carries the same `token` field as the provisioned one).
TYPES: dict[str, str] = {"github": "GitHub", "github_app": "GitHub", "vercel": "Vercel", "insforge": "InsForge",
                         "browser": "Browser", "microsoft365": "Microsoft 365", "telem": "Telem"}
BROWSER = "browser"     # a platform plug: no customer credential; served by the gateway's browser plane
_ALIAS = {"github_app": "github"}
RISKS = ("read", "write", "destructive")
_TOOLS: dict[str, list[dict]] = {}


def _tool(plug: str, name: str, risk: str, description: str, schema: dict):
    assert risk in RISKS
    if plug == "github":
        # An OAuth-consent GitHub plug may cover several repositories; every tool then takes the one
        # it means. A provisioned plug covers one and the argument is not needed.
        schema["properties"].setdefault("repo", _s("Repository as owner/name, when the plug covers several; "
                                                   "the plug's own repository when omitted"))
    def deco(fn):
        _TOOLS.setdefault(plug, []).append({"name": name, "risk": risk, "description": description,
                                            "inputSchema": schema, "fn": fn})
        return fn
    return deco


# The GitHub App permission each tool needs. A plug whose installation was not granted one says so
# on its record (config.permissions_missing), and the refusal names the grant rather than a 403.
_GITHUB_PERMISSION = {
    **{t: "contents" for t in ("get_repo", "get_file_contents", "list_branches", "list_commits", "get_commit",
                               "search_code", "create_or_update_file", "push_files", "create_branch", "delete_file")},
    **{t: "issues" for t in ("list_issues", "get_issue", "get_issue_comments", "search_issues", "create_issue",
                             "update_issue", "add_issue_comment")},
    **{t: "pull_requests" for t in ("list_pull_requests", "get_pull_request", "get_pull_request_files",
                                    "get_pull_request_diff", "create_pull_request", "update_pull_request",
                                    "create_pull_request_review", "merge_pull_request")},
    **{t: "actions" for t in ("list_workflows", "list_workflow_runs", "get_workflow_run", "get_job_logs",
                              "run_workflow", "rerun_workflow_run", "cancel_workflow_run")},
}


def permission_of(plug: str, name: str) -> str | None:
    """The vendor permission a tool needs, where the plug type records grants; None otherwise."""
    return _GITHUB_PERMISSION.get(name) if _ALIAS.get(plug, plug) == "github" else None


def _obj(props: dict, required: tuple = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


def _s(desc: str, **kw) -> dict:
    return {"type": "string", "description": desc, **kw}


def _i(desc: str) -> dict:
    return {"type": "integer", "description": desc}


def _b(desc: str) -> dict:
    return {"type": "boolean", "description": desc}


def tools_of(plug: str) -> list[dict]:
    return list(_TOOLS.get(_ALIAS.get(plug, plug), []))


def split_name(name: str, plugs: list[str]) -> tuple[str, str]:
    """(plug, tool) for an MCP tool name `<plug>_<tool>`, the plug being the longest of `plugs`
    the name starts with (a plug's own name may carry an underscore: github_app). ("", "") when
    none does."""
    for plug in sorted(plugs, key=len, reverse=True):
        if name.startswith(plug + "_"):
            return plug, name[len(plug) + 1:]
    return "", ""


def tool_list(plugs: list[str], enabled: dict | None = None) -> list[dict]:
    """MCP tool descriptors for the plugs a harness is bound to, `<plug>_<tool>` each, narrowed to
    the names `enabled` lists for a plug when it lists any. An underscore, not a dot: the model
    APIs allow no dot in a function name (OpenAI's pattern is ^[a-zA-Z0-9_-]+$), and while
    Claude Code, Codex and pi rewrite an MCP tool's name before offering it, OpenHands passes it
    through and the Responses API refused the replay of a `browser.navigate` call (hr-test,
    2026-09-27)."""
    out = []
    for plug in plugs:
        allow = (enabled or {}).get(plug)
        for t in tools_of(plug):
            if allow is not None and t["name"] not in allow:
                continue
            out.append({"name": f"{plug}_{t['name']}",
                        "description": f"[{TYPES.get(plug, plug)}, {t['risk']}] {t['description']}",
                        "inputSchema": t["inputSchema"],
                        "annotations": {"readOnlyHint": t["risk"] == "read",
                                        "destructiveHint": t["risk"] == "destructive"}})
    return out


def find(plug: str, name: str) -> dict | None:
    return next((t for t in tools_of(plug) if t["name"] == name), None)


async def call(plug: str, name: str, args: dict, fields: dict, config: dict) -> str:
    """Run one tool and answer its result as text for the agent. Raises PlugToolError with the
    vendor's own sentence when the vendor refuses."""
    t = find(plug, name)
    if t is None:
        raise PlugToolError(f"No tool named {plug}.{name} on this server.")
    if not isinstance(args, dict):
        raise PlugToolError("arguments must be an object")
    async with client() as c:
        out = await t["fn"](c, fields, config, args)
    # whole, however long
    return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)


def _pick(d, keys: tuple) -> dict:
    return {k: d.get(k) for k in keys if isinstance(d, dict) and d.get(k) is not None}


def _in_path(value) -> str:
    """A file path, a branch or a search as part of a request's path, its slashes kept. Unquoted, a # or a ? in it ends
    the path there, and the vendor is asked about another file or branch (docs/C#.md became docs/C)."""
    if _dotted(str(value)):
        raise PlugToolError("path must not contain '.' or '..' parts.")
    return quote(str(value), safe="/")


def _in_segment(value) -> str:
    """A name or an id as one part of a request's path: a slash in it is part of the name."""
    _in_path(value)
    return quote(str(value), safe="")


def _file_path(value) -> str:
    """A file's path in a repository or a drive as an agent writes it: ./docs/a.md is docs/a.md. Going up is refused."""
    parts = [x for x in str(value or "").split("/") if x not in ("", ".")]
    _in_path("/".join(parts))
    return "/".join(parts)


def _need(args: dict, key: str):
    v = args.get(key)
    if v is None or v == "":
        raise PlugToolError(f"{key} is required")
    return v


def _whole(args: dict, key: str, default=None, *, minimum: int | None = None) -> int:
    v = args.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if default is not None:
            return default
        raise PlugToolError(f"{key} is required")
    if isinstance(v, bool):
        raise PlugToolError(f"{key} must be a whole number")
    if isinstance(v, int):
        whole = v
    elif isinstance(v, float) and v.is_integer():
        whole = int(v)
    elif isinstance(v, str) and re.fullmatch(r"[+-]?[0-9]{1,20}", v.strip()):
        whole = int(v)
    else:
        raise PlugToolError(f"{key} must be a whole number")
    if whole == 0 and default is not None:
        return default
    if minimum is not None and whole < minimum:
        raise PlugToolError(f"{key} must be at least {minimum}")
    return whole


def _flag(args: dict, key: str, default: bool = False) -> bool:
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        value = value.strip().lower()
        if not value:
            return default
        if value in ("true", "false"):
            return value == "true"
    raise PlugToolError(f"{key} must be true or false")


# ── Microsoft 365: the organization's own Entra application, as the person or as the application ──
# The workspace registers ITS OWN Microsoft Entra application (directory id, application id, client
# secret). Two identities, chosen on the record (`config.mode`):
#   delegated    each person signs in with Microsoft once (the authorization-code flow, run by the
#                registry); the plug keeps that person's refresh token, and every call an agent
#                makes on their behalf runs as them, so SharePoint, OneDrive, Outlook and the
#                directory answer exactly what that person may see. No list of sites or people
#                here: Microsoft's own permissions are the boundary (a private site is private).
#   application  the application's own identity (client credentials), for unattended work, with the
#                permissions an administrator consented to (Sites.Selected narrows SharePoint to the
#                sites the administrator granted). It names the site or person it means.
# Reads only in this slice: files (SharePoint and OneDrive), mail, calendar, sites and people. Each
# call is one audit row (the plugs server writes it) naming the resource it addressed.
MICROSOFT365 = "microsoft365"
GRAPH_API = "https://graph.microsoft.com/v1.0"
ENTRA_LOGIN = "https://login.microsoftonline.com"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
# What a person is asked to consent to when they sign in (delegated); reads only.
M365_DELEGATED_SCOPES = ("openid", "profile", "offline_access", "User.Read", "User.ReadBasic.All",
                         "Sites.Read.All", "Files.Read.All", "Mail.Read", "Calendars.Read")
M365_TEXT_TYPES = ("text/", "application/json", "application/xml", "application/x-yaml", "application/javascript")
M365_TEXT_EXT = (".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".log", ".py", ".js", ".ts")
_m365_tokens: dict[str, tuple[str, float]] = {}      # identity key -> (access token, expires_at)


def m365_person_field(member: str) -> str:
    """The credential field that holds one person's Microsoft refresh token on the plug: short and
    opaque (a hash of the member id), the same derivation the registry writes with."""
    return "rt-" + hashlib.sha256(str(member or "").strip().lower().encode()).hexdigest()[:16]


def m365_mode(fields: dict, config: dict) -> str:
    mode = str(config.get("mode") or "").strip().lower()
    return mode if mode in ("delegated", "application") else "delegated"


def _m365_msg(r: httpx.Response) -> str:
    try:
        d = r.json()
        e = d.get("error") if isinstance(d, dict) else None
        if isinstance(e, dict):
            return str(e.get("message") or e.get("code") or r.text)
        if isinstance(d, dict) and d.get("error_description"):
            return str(d["error_description"])
        if isinstance(d, dict) and d.get("error"):
            return str(d["error"])
    except ValueError:
        pass
    return r.text


def _graph_list(d: dict, key: str, rows: list) -> dict:
    """A list Microsoft answered, under key, led by a notice when Microsoft says it has more than this page (its
    @odata.nextLink): never a part taken for the whole. Microsoft's own most per call applies to top, and a top past
    it is refused in Microsoft's words."""
    if isinstance(d, dict) and d.get("@odata.nextLink"):
        return {"notice": f"Microsoft has more than these {len(rows):,}: ask again with a larger top, or narrow it.", key: rows}
    return {key: rows}


def _led(got: dict) -> dict:
    """The notice, when there is one, first: the first thing the agent reads."""
    return {"notice": got.pop("notice")} if "notice" in got else {}


async def _m365_token(c: httpx.AsyncClient, fields: dict, config: dict) -> str:
    """An access token for Microsoft Graph as the identity the record names, kept until it expires.

    delegated: the calling person's refresh token (the registry stored it when they signed in; the
    plugs server hands the person in `config["member"]`) is redeemed for an access token. A person
    who never signed in, or whose sign-in Microsoft has revoked, is told to sign in on the Plugins
    page: the agent cannot do it for them and must not borrow anyone else's identity.
    application: client credentials, the application's own identity."""
    tenant, client_id, secret = str(config.get("tenant_id") or ""), str(config.get("client_id") or ""), str(fields.get("client_secret") or "")
    if not (tenant and client_id and secret):
        raise PlugToolError("The Microsoft 365 plug needs a directory (tenant) id, an application (client) id and its client secret.")
    if m365_mode(fields, config) == "delegated":
        member = str(config.get("member") or "")
        rt = str(fields.get(m365_person_field(member)) or "") if member else ""
        if not rt:
            raise PlugToolError("The person running this task has not signed in with Microsoft for this workspace. "
                                "Ask them to open Plugins, Microsoft 365, and sign in; the agent then acts as them. "
                                "Do not try another identity.")
        key = f"rt:{tenant}:{client_id}:{rt[-16:]}"
        data = {"client_id": client_id, "client_secret": secret, "grant_type": "refresh_token", "refresh_token": rt, "scope": GRAPH_SCOPE}
        refused = "Microsoft did not accept the person's sign-in ({status}): {why}. They can sign in again on the Plugins page."
    else:
        key = f"app:{tenant}:{client_id}:{secret[-6:]}"
        data = {"client_id": client_id, "client_secret": secret, "grant_type": "client_credentials", "scope": GRAPH_SCOPE}
        refused = "Microsoft Entra refused the application's sign-in ({status}): {why}"
    hit = _m365_tokens.get(key)
    if hit and hit[1] - time.time() > 60:
        return hit[0]
    r = await c.post(f"{ENTRA_LOGIN}/{tenant}/oauth2/v2.0/token", data=data)
    if r.status_code >= 400:
        raise PlugToolError(refused.format(status=r.status_code, why=_m365_msg(r)))
    d = r.json()
    token, ttl = str(d.get("access_token") or ""), int(d.get("expires_in") or 3600)
    if not token:
        raise PlugToolError("Microsoft Entra answered without an access token.")
    _m365_tokens[key] = (token, time.time() + ttl)
    return token


async def _graph(c: httpx.AsyncClient, fields: dict, config: dict, method: str, path: str, *, params=None,
                 headers: dict | None = None, raw: bool = False):
    token = await _m365_token(c, fields, config)
    r = await c.request(method, GRAPH_API + path, params=params,
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})})
    if r.status_code >= 400:
        raise PlugToolError(f"Microsoft Graph answered {r.status_code}: {_m365_msg(r)}")
    if raw:
        return r
    return r.json() if r.content else {}


def _m365_site_ok(site: str) -> str:
    site = site.strip().rstrip("/")
    if not re.fullmatch(r"[a-z0-9.-]+:/[A-Za-z0-9._/-]+", site, re.I):
        raise PlugToolError("site must be hostname:/sites/name, as list_sites shows it.")
    return site


def _m365_person(config: dict, args: dict) -> tuple[str, str]:
    """(Graph prefix, label) for the person a call addresses: `user` when named; otherwise the signed-in
    person (delegated). The application identity must name the person."""
    user = str(args.get("user") or "").strip()
    if user and user.lower() != "me":
        if "/" in user or "?" in user or "$" in user:
            raise PlugToolError("user must be a person's sign-in address.")
        return f"/users/{_in_path(user)}", user
    if m365_mode({}, config) == "delegated":
        return "/me", "you"
    raise PlugToolError("Name the person (user: their sign-in address); the application identity has no self.")


def _m365_drive(config: dict, args: dict) -> tuple[str, str]:
    """The drive root a files call addresses: a SharePoint site's document library (`site`) or a
    person's OneDrive (`user`, or the signed-in person)."""
    if args.get("site"):
        site = _m365_site_ok(str(args["site"]))
        return f"/sites/{site}/drive", f"site {site}"
    prefix, who = _m365_person(config, args)
    return f"{prefix}/drive", f"OneDrive of {who}"


def _file_text(data: bytes) -> str:
    """A text file's text. Windows programs write UTF-16 (Excel's "Unicode Text", PowerShell's >), and name it, or
    UTF-8, in the first bytes: those are no part of the text."""
    return data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", "replace")


def _m365_path(args: dict) -> str:
    return _file_path(str(args.get("path") or "").strip())


_ITEM = ("name", "id", "size", "lastModifiedDateTime", "webUrl")


def _item_out(d: dict) -> dict:
    out = _pick(d, _ITEM)
    out["kind"] = "folder" if "folder" in d else "file"
    if isinstance(d.get("folder"), dict):
        out["children"] = d["folder"].get("childCount")
    if isinstance(d.get("file"), dict):
        out["mimeType"] = d["file"].get("mimeType")
    if isinstance(d.get("parentReference"), dict) and d["parentReference"].get("path"):
        # percent-encoded by Microsoft; the files tools take a path as it is written
        out["folder"] = unquote(str(d["parentReference"]["path"]).split("root:", 1)[-1]) or "/"
    return out


def _site_ref(s: dict) -> str:
    """hostname:/sites/name for a site Graph returned, from its webUrl."""
    url = str(s.get("webUrl") or "")
    m = re.match(r"https?://([^/]+)(/.*)?$", url)
    return f"{m.group(1)}:{m.group(2) or '/'}" if m else str(s.get("id") or "")


@_tool("microsoft365", "resources", "read",
       "Whose identity this plug runs as and how to address things: read it first. Files live in a SharePoint "
       "site (site: hostname:/sites/name, see list_sites) or a person's OneDrive; mail and calendar belong to "
       "a person. As a signed-in person, calls with no site or user are your own.", _obj({}))
async def _(c, f, cfg, a):
    mode = m365_mode(f, cfg)
    out = {"tenant_id": cfg.get("tenant_id"), "identity": "the application (client credentials); reads only",
           "tools": {"sites": "list_sites", "files": "list_files, search_files, read_file (site or user)",
                     "mail": "list_mail, read_mail (user)", "calendar": "list_events (user)", "directory": "find_people"}}
    if mode == "delegated":
        me = await _graph(c, f, cfg, "GET", "/me", params={"$select": "displayName,userPrincipalName,mail,jobTitle"})
        out["identity"] = f"you, signed in as {me.get('userPrincipalName') or me.get('mail') or ''} ({me.get('displayName') or ''}); reads only"
        out["you"] = _pick(me, ("displayName", "userPrincipalName", "mail", "jobTitle"))
        out["note"] = "What you may read on SharePoint, OneDrive and Outlook is what your account may read."
    return out


@_tool("microsoft365", "find_people", "read",
       "People in the organization's directory matching a name or address: display name, sign-in address, mail, title, department.",
       _obj({"query": _s("A name, part of a name, or an address"), "top": _i("How many (default 10)")}, ("query",)))
async def _(c, f, cfg, a):
    q = str(_need(a, "query")).replace('"', "")
    top = _whole(a, "top", 10, minimum=1)
    d = await _graph(c, f, cfg, "GET", "/users",
                     params={"$search": f'"displayName:{q}" OR "mail:{q}" OR "userPrincipalName:{q}"',
                             "$select": "id,displayName,userPrincipalName,mail,jobTitle,department", "$top": top},
                     headers={"ConsistencyLevel": "eventual"})
    people = [_pick(u, ("id", "displayName", "userPrincipalName", "mail", "jobTitle", "department")) for u in d.get("value") or []]
    return _graph_list(d, "people", people) if d.get("@odata.nextLink") else people


@_tool("microsoft365", "list_sites", "read",
       "SharePoint sites this identity can see, by a search word (or all of them): name, address, and the "
       "`site` form the files tools take.",
       _obj({"query": _s("A word in the site's name; * for every site"), "top": _i("How many (default 25)")}))
async def _(c, f, cfg, a):
    q = str(a.get("query") or "*").replace("'", "")
    d = await _graph(c, f, cfg, "GET", "/sites", params={"search": q, "$select": "id,name,displayName,webUrl",
                                                           "$top": _whole(a, "top", 25, minimum=1)})
    sites = [{"site": _site_ref(s), **_pick(s, ("name", "displayName", "webUrl", "id"))} for s in d.get("value") or []]
    return _graph_list(d, "sites", sites) if d.get("@odata.nextLink") else sites


@_tool("microsoft365", "list_files", "read",
       "Files and folders at a path of a SharePoint site's document library, a person's OneDrive, or your own.",
       _obj({"site": _s("SharePoint site as hostname:/sites/name (from list_sites)"),
             "user": _s("A person's sign-in address, for their OneDrive; omit for your own"),
             "path": _s("Folder path under the root; empty for the root"), "top": _i("How many (default 50)")}))
async def _(c, f, cfg, a):
    root, where = _m365_drive(cfg, a)
    path = _m365_path(a)
    url = f"{root}/root/children" if not path else f"{root}/root:/{_in_path(path)}:/children"
    d = await _graph(c, f, cfg, "GET", url, params={"$select": "name,id,size,lastModifiedDateTime,webUrl,folder,file,parentReference",
                                                    "$top": _whole(a, "top", 50, minimum=1)})
    items = _graph_list(d, "items", [_item_out(x) for x in d.get("value") or []])
    return {**_led(items), "resource": where, "path": "/" + path, **items}


@_tool("microsoft365", "search_files", "read",
       "Search a site's document library, a person's OneDrive, or your own, by name or content.",
       _obj({"site": _s("SharePoint site as hostname:/sites/name"), "user": _s("A person's sign-in address; omit for your own"),
             "query": _s("Words to search for"), "top": _i("How many (default 25)")}, ("query",)))
async def _(c, f, cfg, a):
    root, where = _m365_drive(cfg, a)
    q = quote(str(_need(a, "query")).replace("'", "''"), safe="")
    d = await _graph(c, f, cfg, "GET", f"{root}/root/search(q='{q}')",
                     params={"$select": "name,id,size,lastModifiedDateTime,webUrl,folder,file,parentReference", "$top": _whole(a, "top", 25, minimum=1)})
    items = _graph_list(d, "items", [_item_out(x) for x in d.get("value") or []])
    return {**_led(items), "resource": where, "query": a.get("query"), **items}


@_tool("microsoft365", "read_file", "read",
       "The content of a text file (txt, md, csv, json, yaml, xml, html, code) at a path of a site, a person's "
       "OneDrive, or your own; for another file type, its facts and address, not its bytes.",
       _obj({"site": _s("SharePoint site as hostname:/sites/name"), "user": _s("A person's sign-in address; omit for your own"),
             "path": _s("File path under the root"),
             "max_chars": _i("At most this many characters of text; all of it when omitted")}, ("path",)))
async def _(c, f, cfg, a):
    root, where = _m365_drive(cfg, a)
    path = _m365_path(a)
    if not path:
        raise PlugToolError("path names the file to read.")
    # All of the text unless the agent asks for less; at least one character when it does.
    asked = _whole(a, "max_chars", 0)
    cap = max(1, asked) if asked else 0
    meta = await _graph(c, f, cfg, "GET", f"{root}/root:/{_in_path(path)}", params={"$select": "name,id,size,lastModifiedDateTime,webUrl,file,folder"})
    if "folder" in meta:
        raise PlugToolError(f"{path} is a folder; list_files reads its entries.")
    mime = str((meta.get("file") or {}).get("mimeType") or "")
    name = str(meta.get("name") or path)
    texty = any(mime.startswith(t) for t in M365_TEXT_TYPES) or name.lower().endswith(M365_TEXT_EXT)
    out = {"resource": where, "path": "/" + path, **_pick(meta, ("name", "size", "lastModifiedDateTime", "webUrl")), "mimeType": mime}
    if not texty:
        out["note"] = "Not a text file: its bytes are not read here. The person can open it at webUrl."
        return out
    r = await _graph(c, f, cfg, "GET", f"{root}/root:/{_in_path(path)}:/content", raw=True)
    text = _file_text(r.content)
    out["content"] = text[:cap] if cap else text
    if cap and len(text) > cap:
        out["truncated"] = f"{len(text) - cap} more characters not shown"
    return out


_MAIL = ("id", "subject", "receivedDateTime", "isRead", "hasAttachments", "bodyPreview", "webLink")


def _addr(x) -> str:
    e = x.get("emailAddress") if isinstance(x, dict) else None
    return f"{e.get('name') or ''} <{e.get('address') or ''}>".strip() if isinstance(e, dict) else ""


@_tool("microsoft365", "list_mail", "read",
       "The newest messages in a folder of a mailbox (yours, or a person's): subject, sender, date, a preview.",
       _obj({"user": _s("The person's sign-in address; omit for your own mailbox"),
             "folder": _s("inbox (default), sentitems, drafts, archive, or a folder id"),
             "search": _s("Words to search for in the folder"), "top": _i("How many (default 20)")}))
async def _(c, f, cfg, a):
    prefix, who = _m365_person(cfg, a)
    folder = str(a.get("folder") or "inbox").strip()
    params = {"$select": "id,subject,from,receivedDateTime,isRead,hasAttachments,bodyPreview,webLink", "$top": _whole(a, "top", 20, minimum=1)}
    if a.get("search"):
        params["$search"] = '"' + str(a["search"]).replace('"', "") + '"'
    else:
        params["$orderby"] = "receivedDateTime desc"
    d = await _graph(c, f, cfg, "GET", f"{prefix}/mailFolders/{folder}/messages", params=params)
    got = _graph_list(d, "messages", [{**_pick(m, _MAIL), "from": _addr(m.get("from"))} for m in d.get("value") or []])
    return {**_led(got), "resource": f"mailbox of {who}", "folder": folder, **got}


@_tool("microsoft365", "read_mail", "read",
       "One message of a mailbox (yours, or a person's), as text: subject, sender, recipients, date, body.",
       _obj({"user": _s("The person's sign-in address; omit for your own mailbox"), "id": _s("The message id from list_mail")}, ("id",)))
async def _(c, f, cfg, a):
    prefix, who = _m365_person(cfg, a)
    mid = str(_need(a, "id"))
    m = await _graph(c, f, cfg, "GET", f"{prefix}/messages/{mid}",
                     params={"$select": "id,subject,from,toRecipients,ccRecipients,receivedDateTime,hasAttachments,body,webLink"},
                     headers={"Prefer": 'outlook.body-content-type="text"'})
    body = str((m.get("body") or {}).get("content") or "")
    return {"resource": f"mailbox of {who}", **_pick(m, ("id", "subject", "receivedDateTime", "hasAttachments", "webLink")),
            "from": _addr(m.get("from")), "to": [_addr(x) for x in m.get("toRecipients") or []], "cc": [_addr(x) for x in m.get("ccRecipients") or []],
            "body": body}


@_tool("microsoft365", "list_events", "read",
       "A calendar (yours, or a person's) between two moments: subject, start and end (in the timeZone given with them), location, organizer, attendees.",
       _obj({"user": _s("The person's sign-in address; omit for your own calendar"), "start": _s("ISO 8601 start, e.g. 2026-09-29T00:00:00Z"),
             "end": _s("ISO 8601 end"), "top": _i("How many (default 50)")}, ("start", "end")))
async def _(c, f, cfg, a):
    prefix, who = _m365_person(cfg, a)
    d = await _graph(c, f, cfg, "GET", f"{prefix}/calendarView",
                     params={"startDateTime": str(_need(a, "start")), "endDateTime": str(_need(a, "end")),
                             "$select": "id,subject,start,end,location,organizer,attendees,isAllDay,webLink",
                             "$orderby": "start/dateTime", "$top": _whole(a, "top", 50, minimum=1)})
    out = []
    for e in d.get("value") or []:
        out.append({**_pick(e, ("id", "subject", "isAllDay", "webLink")),
                    "start": (e.get("start") or {}).get("dateTime"), "end": (e.get("end") or {}).get("dateTime"),
                    # dateTime carries no offset: Microsoft names the zone beside it (UTC unless another is asked for)
                    "timeZone": (e.get("start") or {}).get("timeZone"),
                    "location": (e.get("location") or {}).get("displayName"), "organizer": _addr(e.get("organizer")),
                    "attendees": [_addr(x) for x in e.get("attendees") or []]})
    got = _graph_list(d, "events", out)
    return {**_led(got), "resource": f"calendar of {who}", **got}


# ── GitHub: the company repository, through an installation token scoped to it ───────────────
def _gh_msg(r: httpx.Response) -> str:
    try:
        d = r.json()
        return str(d.get("message") or d) if isinstance(d, dict) else r.text
    except ValueError:
        return r.text


async def _gh(c: httpx.AsyncClient, fields: dict, method: str, path: str, *, body=None, params=None,
              accept: str = "application/vnd.github+json", text: bool = False, raw: bool = False):
    r = await c.request(method, GITHUB_API + path, json=body, params=params,
                        headers={"Authorization": f"Bearer {fields.get('token', '')}", "Accept": accept,
                                 "X-GitHub-Api-Version": "2022-11-28"})
    if r.status_code >= 400:
        raise PlugToolError(f"GitHub answered {r.status_code}: {_gh_msg(r)}")
    if raw:
        return r
    if text:
        return r.text
    return r.json() if r.content else {}


GH_PER_PAGE_MAX = 100          # GitHub's own most per page


def _gh_page_args(default: int = 30) -> dict:
    return {"per_page": _i(f"How many a page, at most {GH_PER_PAGE_MAX} (GitHub's own most); {default} when omitted"),
            "page": _i("Which page, counting from 1, as a notice names it")}


async def _gh_page(c, f, path: str, a: dict, params: dict | None = None, *, default: int = 30):
    """One page of a GitHub list: (what GitHub answered, the notice when it has more). per_page goes up to GitHub's own
    most, and when GitHub's Link header names a next page the notice says so and which page to ask for, so a page is
    never taken for the whole."""
    page = _whole(a, "page", 1, minimum=1)
    params = {**(params or {}), "per_page": min(_whole(a, "per_page", default, minimum=1), GH_PER_PAGE_MAX), "page": page}
    r = await _gh(c, f, "GET", path, params=params, raw=True)
    d = r.json() if r.content else {}
    more = 'rel="next"' in str(r.headers.get("link") or "")
    return d, (f"GitHub has more: this is page {page}, at most {params['per_page']} a page. Read on with page={page + 1}."
               if more else "")


def _gh_led(notice: str, rows: list, key: str = "items"):
    """A list as the agent reads it: the list itself, or led by the notice when there is more."""
    return {"notice": notice, key: rows} if notice else rows


def _repo(config: dict, args: dict | None = None) -> str:
    """The repository a call addresses: the one asked for when the plug covers several (config.repos),
    else the plug's own (config.repo). Never one outside the plug."""
    repos = [r for r in (config.get("repos") or []) if isinstance(r, str)]
    own = str(config.get("repo") or "")
    want = str((args or {}).get("repo") or "")
    if want:
        if "/" not in want or want not in (repos or [own]):
            raise PlugToolError(f"the GitHub plug does not cover {want}; it covers "
                                + (", ".join(repos) if repos else (own or "no repository")))
        return want
    if "/" in own:
        return own
    if repos:
        raise PlugToolError("the GitHub plug covers several repositories; pass repo, one of " + ", ".join(repos))
    raise PlugToolError("the GitHub plug names no repository; reconnect it in the workspace's Plugs page")


def _branch(config: dict, args: dict, key: str = "branch") -> str:
    return str(args.get(key) or config.get("default_branch") or "main")


_ISSUE = ("number", "title", "state", "html_url", "created_at", "updated_at", "body")
_PULL = ("number", "title", "state", "html_url", "draft", "merged", "mergeable", "created_at", "updated_at", "body")
_COMMIT_KEYS = ("sha", "html_url")


def _user(d) -> str:
    return str(((d or {}).get("user") or {}).get("login") or "")


def _issue_out(d: dict) -> dict:
    return {**_pick(d, _ISSUE), "user": _user(d), "labels": [x.get("name") for x in d.get("labels") or [] if isinstance(x, dict)]}


def _pull_out(d: dict) -> dict:
    return {**_pick(d, _PULL), "user": _user(d), "head": (d.get("head") or {}).get("ref"),
            "base": (d.get("base") or {}).get("ref")}


def _commit_out(d: dict) -> dict:
    c = d.get("commit") or {}
    return {**_pick(d, _COMMIT_KEYS), "message": c.get("message"),
            "author": (c.get("author") or {}).get("name"), "date": (c.get("author") or {}).get("date")}


@_tool("github", "get_repo", "read", "The company repository: name, default branch, visibility, url.",
       _obj({}))
async def _(c, f, cfg, a):
    d = await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}")
    return _pick(d, ("full_name", "default_branch", "private", "html_url", "description", "pushed_at", "size", "open_issues_count"))


@_tool("github", "get_file_contents", "read",
       "Read a file (decoded text) or list a directory at a path, on a branch or commit.",
       _obj({"path": _s("File or directory path; empty for the repository root"),
             "ref": _s("Branch, tag or commit sha; the default branch when omitted")}, ("path",)))
async def _(c, f, cfg, a):
    path = _file_path(a.get("path"))
    d = await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/contents/{_in_path(path)}", params={"ref": a["ref"]} if a.get("ref") else None)
    if isinstance(d, list):
        return {"path": path, "entries": [_pick(e, ("name", "path", "type", "size", "sha")) for e in d]}
    if d.get("encoding") == "base64" and d.get("content") is not None:
        raw = base64.b64decode(d["content"])
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            return {**_pick(d, ("path", "sha", "size")), "binary": True}
        return {**_pick(d, ("path", "sha", "size")), "content": content}
    return _pick(d, ("path", "sha", "size", "type", "download_url"))


@_tool("github", "list_branches", "read", "Branches of the repository with their head commits.", _obj(_gh_page_args(100)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/branches", a, default=100)
    return _gh_led(more, [{"name": b.get("name"), "sha": (b.get("commit") or {}).get("sha"), "protected": b.get("protected")}
                          for b in d])


@_tool("github", "list_commits", "read", "Recent commits, optionally on one branch or touching one path.",
       _obj({"sha": _s("Branch name or commit sha to start from"), "path": _s("Only commits touching this path"),
             **_gh_page_args()}))
async def _(c, f, cfg, a):
    params = {k: a[k] for k in ("sha", "path") if a.get(k)}
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/commits", a, params)
    return _gh_led(more, [_commit_out(x) for x in d])


@_tool("github", "get_commit", "read", "One commit with the files it changed.",
       _obj({"sha": _s("Commit sha or ref"), "page": _i("Which page of its files, counting from 1, as a notice names it")}, ("sha",)))
async def _(c, f, cfg, a):
    page = _whole(a, "page", 1, minimum=1)
    r = await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/commits/{_in_path(_need(a, 'sha'))}",
                  params={"page": page} if page > 1 else None, raw=True)
    d = r.json()
    # GitHub gives a commit's files 300 at a time and names the next page in its Link header
    more = {"notice": f"GitHub has more files of this commit: this is page {page}. Read on with page={page + 1}."} \
        if 'rel="next"' in str(r.headers.get("link") or "") else {}
    return {**more, **_commit_out(d), "stats": d.get("stats"),
            "files": [_pick(x, ("filename", "status", "additions", "deletions")) for x in d.get("files") or []]}


@_tool("github", "search_code", "read", "Search code in the repository (GitHub code search syntax).",
       _obj({"query": _s("Search terms; the repository qualifier is added for you"), **_gh_page_args(100)}, ("query",)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, "/search/code", a, {"q": f"{_need(a, 'query')} repo:{_repo(cfg, a)}"}, default=100)
    return {**({"notice": more} if more else {}), "total": d.get("total_count"),
            "items": [_pick(x, ("path", "sha", "html_url")) for x in d.get("items") or []]}


@_tool("github", "list_issues", "read", "Issues of the repository (pull requests excluded).",
       _obj({"state": _s("open, closed or all", enum=["open", "closed", "all"]), "labels": _s("Comma-separated label names"),
             **_gh_page_args()}))
async def _(c, f, cfg, a):
    params = {k: a[k] for k in ("state", "labels") if a.get(k)}
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/issues", a, params)
    return _gh_led(more, [_issue_out(x) for x in d if "pull_request" not in x])


@_tool("github", "get_issue", "read", "One issue.", _obj({"number": _i("Issue number")}, ("number",)))
async def _(c, f, cfg, a):
    return _issue_out(await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/issues/{_whole(a, 'number', minimum=1)}"))


@_tool("github", "get_issue_comments", "read", "Comments on an issue or pull request.",
       _obj({"number": _i("Issue or pull request number"), **_gh_page_args(100)}, ("number",)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/issues/{_whole(a, 'number', minimum=1)}/comments", a, default=100)
    return _gh_led(more, [{**_pick(x, ("id", "body", "created_at", "html_url")), "user": _user(x)} for x in d])


@_tool("github", "search_issues", "read", "Search issues and pull requests in the repository.",
       _obj({"query": _s("Search terms; the repository qualifier is added for you"), **_gh_page_args(100)}, ("query",)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, "/search/issues", a, {"q": f"{_need(a, 'query')} repo:{_repo(cfg, a)}"}, default=100)
    return {**({"notice": more} if more else {}), "total": d.get("total_count"),
            "items": [_issue_out(x) for x in d.get("items") or []]}


@_tool("github", "list_pull_requests", "read", "Pull requests of the repository.",
       _obj({"state": _s("open, closed or all", enum=["open", "closed", "all"]), **_gh_page_args()}))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/pulls", a, {"state": a.get("state") or "open"})
    return _gh_led(more, [_pull_out(x) for x in d])


@_tool("github", "get_pull_request", "read", "One pull request.", _obj({"number": _i("Pull request number")}, ("number",)))
async def _(c, f, cfg, a):
    return _pull_out(await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}"))


@_tool("github", "get_pull_request_files", "read", "Files a pull request changes.",
       _obj({"number": _i("Pull request number"), **_gh_page_args(100)}, ("number",)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}/files", a, default=100)
    return _gh_led(more, [_pick(x, ("filename", "status", "additions", "deletions", "patch")) for x in d])


@_tool("github", "get_pull_request_diff", "read", "The unified diff of a pull request.",
       _obj({"number": _i("Pull request number")}, ("number",)))
async def _(c, f, cfg, a):
    return await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}",
                     accept="application/vnd.github.diff", text=True)


@_tool("github", "list_workflows", "read", "GitHub Actions workflows of the repository.", _obj(_gh_page_args(100)))
async def _(c, f, cfg, a):
    d, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/actions/workflows", a, default=100)
    return _gh_led(more, [_pick(x, ("id", "name", "path", "state")) for x in d.get("workflows") or []])


@_tool("github", "list_workflow_runs", "read", "Recent workflow runs, for one workflow or all.",
       _obj({"workflow_id": _s("Workflow id or file name (ci.yml); all workflows when omitted"),
             "branch": _s("Only runs on this branch"), **_gh_page_args(20)}))
async def _(c, f, cfg, a):
    params = {"branch": a["branch"]} if a.get("branch") else {}
    path = (f"/repos/{_repo(cfg, a)}/actions/workflows/{_in_segment(a['workflow_id'])}/runs" if a.get("workflow_id")
            else f"/repos/{_repo(cfg, a)}/actions/runs")
    d, more = await _gh_page(c, f, path, a, params, default=20)
    return _gh_led(more, [_pick(x, ("id", "name", "head_branch", "head_sha", "status", "conclusion", "html_url", "created_at",
                                    "run_number")) for x in d.get("workflow_runs") or []])


@_tool("github", "get_workflow_run", "read", "One workflow run with its jobs.",
       _obj({"run_id": _i("Run id"), **_gh_page_args(100)}, ("run_id",)))
async def _(c, f, cfg, a):
    rid = _whole(a, "run_id", minimum=1)
    d = await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/actions/runs/{rid}")
    jobs, more = await _gh_page(c, f, f"/repos/{_repo(cfg, a)}/actions/runs/{rid}/jobs", a, default=100)
    return {**({"notice": more} if more else {}),
            **_pick(d, ("id", "name", "head_branch", "head_sha", "status", "conclusion", "html_url", "created_at", "updated_at")),
            "jobs": [_pick(j, ("id", "name", "status", "conclusion", "started_at", "completed_at")) for j in jobs.get("jobs") or []]}


@_tool("github", "get_job_logs", "read", "The whole log of one workflow job.", _obj({"job_id": _i("Job id")}, ("job_id",)))
async def _(c, f, cfg, a):
    # whole, however long
    return await _gh(c, f, "GET", f"/repos/{_repo(cfg, a)}/actions/jobs/{_whole(a, 'job_id', minimum=1)}/logs", accept="*/*", text=True)


async def _gh_sha_of(c, f, repo: str, path: str, branch: str) -> str | None:
    r = await c.get(f"{GITHUB_API}/repos/{repo}/contents/{_in_path(path)}", params={"ref": branch},
                    headers={"Authorization": f"Bearer {f.get('token', '')}", "Accept": "application/vnd.github+json"})
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise PlugToolError(f"GitHub answered {r.status_code}: {_gh_msg(r)}")
    d = r.json()
    return d.get("sha") if isinstance(d, dict) else None


@_tool("github", "create_or_update_file", "write", "Create or update one file with a commit.",
       _obj({"path": _s("File path"), "content": _s("The whole file content (text)"),
             "message": _s("Commit message"), "branch": _s("Branch; the default branch when omitted"),
             "sha": _s("The file's current blob sha when updating; looked up when omitted")},
            ("path", "content", "message")))
async def _(c, f, cfg, a):
    repo, path, branch = _repo(cfg, a), _file_path(_need(a, "path")), _branch(cfg, a)
    body = {"message": _need(a, "message"), "branch": branch,
            "content": base64.b64encode(str(a.get("content") or "").encode()).decode()}
    sha = a.get("sha") or await _gh_sha_of(c, f, repo, path, branch)
    if sha:
        body["sha"] = sha
    d = await _gh(c, f, "PUT", f"/repos/{repo}/contents/{_in_path(path)}", body=body)
    return {"path": path, "branch": branch, "sha": (d.get("content") or {}).get("sha"),
            "commit": (d.get("commit") or {}).get("sha"), "html_url": (d.get("content") or {}).get("html_url")}


@_tool("github", "push_files", "destructive", "Commit several files to a branch at once (one commit). Prefer a branch and a pull request over a shared branch.",
       _obj({"branch": _s("Branch to commit to"), "message": _s("Commit message"),
             "files": {"type": "array", "description": "Files to write", "items": _obj({"path": _s("File path"), "content": _s("Whole file content")}, ("path", "content"))}},
            ("branch", "message", "files")))
async def _(c, f, cfg, a):
    repo, branch = _repo(cfg, a), str(_need(a, "branch"))
    files = a.get("files") or []
    if not files:
        raise PlugToolError("files is empty")
    ref_path = _in_path(branch)
    paths = [_file_path(_need(x, "path")) for x in files]      # all of them before the first request
    ref = await _gh(c, f, "GET", f"/repos/{repo}/git/ref/heads/{ref_path}")
    head = (ref.get("object") or {}).get("sha")
    base = await _gh(c, f, "GET", f"/repos/{repo}/git/commits/{head}")
    base_tree = (base.get("tree") or {}).get("sha")
    # a tree entry sets the file's mode too: a script that could be run stays one
    now = await _gh(c, f, "GET", f"/repos/{repo}/git/trees/{base_tree}", params={"recursive": 1})
    runs = {e.get("path") for e in now.get("tree") or [] if e.get("mode") == "100755"}
    tree = await _gh(c, f, "POST", f"/repos/{repo}/git/trees", body={
        "base_tree": base_tree,
        "tree": [{"path": path, "mode": "100755" if path in runs else "100644", "type": "blob", "content": str(x.get("content") or "")}
                 for x, path in zip(files, paths)]})
    commit = await _gh(c, f, "POST", f"/repos/{repo}/git/commits",
                       body={"message": _need(a, "message"), "tree": tree.get("sha"), "parents": [head]})
    await _gh(c, f, "PATCH", f"/repos/{repo}/git/refs/heads/{ref_path}", body={"sha": commit.get("sha")})
    out = {"branch": branch, "commit": commit.get("sha"), "files": len(files)}
    unread = [p for p in paths if p not in {e.get("path") for e in now.get("tree") or []}] if now.get("truncated") else []
    if unread:
        out["note"] = ("The repository has more files than GitHub lists at once, and these were not among the listed ones, so they "
                       f"were written as ordinary files: {', '.join(unread)}. If one of them is a script that ran before, make it "
                       "executable again.")
    return out


@_tool("github", "create_branch", "write", "Create a branch from another branch (the default branch when not named).",
       _obj({"branch": _s("New branch name"), "from_branch": _s("Branch to start from")}, ("branch",)))
async def _(c, f, cfg, a):
    repo, name = _repo(cfg, a), str(_need(a, "branch"))
    src = await _gh(c, f, "GET", f"/repos/{repo}/git/ref/heads/{_in_path(_branch(cfg, a, 'from_branch'))}")
    d = await _gh(c, f, "POST", f"/repos/{repo}/git/refs", body={"ref": f"refs/heads/{name}", "sha": (src.get("object") or {}).get("sha")})
    return {"branch": name, "sha": (d.get("object") or {}).get("sha")}


@_tool("github", "delete_file", "destructive", "Delete one file with a commit.",
       _obj({"path": _s("File path"), "message": _s("Commit message"), "branch": _s("Branch; the default branch when omitted"),
             "sha": _s("The file's blob sha; looked up when omitted")}, ("path", "message")))
async def _(c, f, cfg, a):
    repo, path, branch = _repo(cfg, a), _file_path(_need(a, "path")), _branch(cfg, a)
    sha = a.get("sha") or await _gh_sha_of(c, f, repo, path, branch)
    if not sha:
        raise PlugToolError(f"no file at {path} on {branch}")
    d = await _gh(c, f, "DELETE", f"/repos/{repo}/contents/{_in_path(path)}", body={"message": _need(a, "message"), "branch": branch, "sha": sha})
    return {"path": path, "branch": branch, "commit": (d.get("commit") or {}).get("sha")}


@_tool("github", "create_issue", "write", "Open an issue.",
       _obj({"title": _s("Title"), "body": _s("Body (markdown)"),
             "labels": {"type": "array", "items": {"type": "string"}, "description": "Label names"},
             "assignees": {"type": "array", "items": {"type": "string"}, "description": "GitHub logins"}}, ("title",)))
async def _(c, f, cfg, a):
    body = {"title": _need(a, "title"), **{k: a[k] for k in ("body", "labels", "assignees") if a.get(k)}}
    return _issue_out(await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/issues", body=body))


@_tool("github", "update_issue", "write", "Edit an issue's title, body, state or labels.",
       _obj({"number": _i("Issue number"), "title": _s("New title"), "body": _s("New body"),
             "state": _s("open or closed", enum=["open", "closed"]),
             "labels": {"type": "array", "items": {"type": "string"}, "description": "Label names (replaces the set)"}}, ("number",)))
async def _(c, f, cfg, a):
    body = {k: a[k] for k in ("title", "body", "state", "labels") if a.get(k) is not None}
    return _issue_out(await _gh(c, f, "PATCH", f"/repos/{_repo(cfg, a)}/issues/{_whole(a, 'number', minimum=1)}", body=body))


@_tool("github", "add_issue_comment", "write", "Comment on an issue or pull request.",
       _obj({"number": _i("Issue or pull request number"), "body": _s("Comment (markdown)")}, ("number", "body")))
async def _(c, f, cfg, a):
    d = await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/issues/{_whole(a, 'number', minimum=1)}/comments", body={"body": _need(a, "body")})
    return {**_pick(d, ("id", "html_url", "created_at")), "user": _user(d)}


@_tool("github", "create_pull_request", "write", "Open a pull request from a branch.",
       _obj({"title": _s("Title"), "head": _s("Branch with the changes"), "base": _s("Branch to merge into; the default branch when omitted"),
             "body": _s("Description (markdown)"), "draft": _b("Open as a draft")}, ("title", "head")))
async def _(c, f, cfg, a):
    body = {"title": _need(a, "title"), "head": _need(a, "head"), "base": _branch(cfg, a, "base"),
            **{k: a[k] for k in ("body", "draft") if a.get(k) is not None}}
    return _pull_out(await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/pulls", body=body))


@_tool("github", "update_pull_request", "write", "Edit a pull request's title, body, state or base.",
       _obj({"number": _i("Pull request number"), "title": _s("New title"), "body": _s("New body"),
             "state": _s("open or closed", enum=["open", "closed"]), "base": _s("New base branch")}, ("number",)))
async def _(c, f, cfg, a):
    body = {k: a[k] for k in ("title", "body", "state", "base") if a.get(k) is not None}
    return _pull_out(await _gh(c, f, "PATCH", f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}", body=body))


@_tool("github", "create_pull_request_review", "write", "Review a pull request: approve, request changes or comment.",
       _obj({"number": _i("Pull request number"), "event": _s("APPROVE, REQUEST_CHANGES or COMMENT", enum=["APPROVE", "REQUEST_CHANGES", "COMMENT"]),
             "body": _s("Review text")}, ("number", "event")))
async def _(c, f, cfg, a):
    body = {"event": _need(a, "event"), **({"body": a["body"]} if a.get("body") else {})}
    d = await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}/reviews", body=body)
    return {**_pick(d, ("id", "state", "html_url", "submitted_at")), "user": _user(d)}


@_tool("github", "merge_pull_request", "destructive", "Merge a pull request into its base branch.",
       _obj({"number": _i("Pull request number"), "merge_method": _s("merge, squash or rebase", enum=["merge", "squash", "rebase"]),
             "commit_title": _s("Title of the merge commit")}, ("number",)))
async def _(c, f, cfg, a):
    body = {k: a[k] for k in ("merge_method", "commit_title") if a.get(k)}
    d = await _gh(c, f, "PUT", f"/repos/{_repo(cfg, a)}/pulls/{_whole(a, 'number', minimum=1)}/merge", body=body)
    return _pick(d, ("sha", "merged", "message"))


@_tool("github", "run_workflow", "write", "Dispatch a workflow run on a branch.",
       _obj({"workflow_id": _s("Workflow id or file name (ci.yml)"), "ref": _s("Branch or tag"),
             "inputs": {"type": "object", "description": "Workflow inputs", "additionalProperties": {"type": "string"}}}, ("workflow_id", "ref")))
async def _(c, f, cfg, a):
    body = {"ref": _need(a, "ref"), **({"inputs": a["inputs"]} if isinstance(a.get("inputs"), dict) else {})}
    await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/actions/workflows/{_in_segment(_need(a, 'workflow_id'))}/dispatches", body=body)
    return {"dispatched": True, "workflow_id": a["workflow_id"], "ref": a["ref"]}


@_tool("github", "rerun_workflow_run", "write", "Re-run a workflow run.", _obj({"run_id": _i("Run id")}, ("run_id",)))
async def _(c, f, cfg, a):
    rid = _whole(a, "run_id", minimum=1)
    await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/actions/runs/{rid}/rerun")
    return {"rerun": True, "run_id": rid}


@_tool("github", "cancel_workflow_run", "write", "Cancel a workflow run.", _obj({"run_id": _i("Run id")}, ("run_id",)))
async def _(c, f, cfg, a):
    rid = _whole(a, "run_id", minimum=1)
    await _gh(c, f, "POST", f"/repos/{_repo(cfg, a)}/actions/runs/{rid}/cancel")
    return {"cancelled": True, "run_id": rid}


# ── Vercel: the company project, through a project-scoped token ───────────────────────────────
def _vc_msg(r: httpx.Response) -> str:
    try:
        d = r.json()
        return str(((d.get("error") or {}).get("message")) or d) if isinstance(d, dict) else r.text
    except ValueError:
        return r.text


async def _vc(c: httpx.AsyncClient, fields: dict, config: dict, method: str, path: str, *, body=None, params=None):
    params = {**(params or {})}
    if config.get("team_id"):
        params["teamId"] = config["team_id"]
    r = await c.request(method, VERCEL_API + path, json=body, params=params,
                        headers={"Authorization": f"Bearer {fields.get('token', '')}"})
    if r.status_code >= 400:
        raise PlugToolError(f"Vercel answered {r.status_code}: {_vc_msg(r)}")
    return r.json() if r.content else {}


def _project(config: dict) -> str:
    pid = str(config.get("project_id") or config.get("project") or "")
    if not pid:
        raise PlugToolError("the Vercel plug names no project; reconnect it in the workspace's Plugs page")
    return pid


_DEPLOY = ("uid", "id", "url", "name", "state", "readyState", "target", "createdAt", "ready", "errorMessage", "inspectorUrl")


def _deploy_out(d: dict) -> dict:
    out = _pick(d, _DEPLOY)
    if out.get("uid") and not out.get("id"):
        out["id"] = out.pop("uid")
    meta = d.get("meta") or {}
    for k in ("githubCommitRef", "githubCommitSha", "githubCommitMessage"):
        if meta.get(k):
            out[k] = meta[k]
    if d.get("alias"):
        out["alias"] = d["alias"]
    return out


@_tool("vercel", "get_project", "read", "The company project: framework, linked repository, domains, latest deployment.", _obj({}))
async def _(c, f, cfg, a):
    d = await _vc(c, f, cfg, "GET", f"/v9/projects/{_project(cfg)}")
    doms = await _vc(c, f, cfg, "GET", f"/v9/projects/{_project(cfg)}/domains")
    latest = [(_deploy_out(x)) for x in d.get("latestDeployments") or []]
    return {**_pick(d, ("id", "name", "framework", "nodeVersion", "rootDirectory", "updatedAt")),
            "link": _pick(d.get("link") or {}, ("type", "org", "repo", "repoId", "productionBranch")),
            "domains": [x.get("name") for x in doms.get("domains") or []], "latestDeployments": latest}


@_tool("vercel", "list_deployments", "read", "Recent deployments with state and url, newest first.",
       _obj({"limit": _i("How many (default 20); Vercel's own most per call applies"),
             "state": _s("Only this state (READY, ERROR, BUILDING, QUEUED, CANCELED)"),
             "target": _s("production or preview", enum=["production", "preview"]),
             "until": _i("Only deployments made before this time, as a notice gives it, to read on")}))
async def _(c, f, cfg, a):
    params = {"projectId": _project(cfg), "limit": _whole(a, "limit", 20, minimum=1)}
    for k in ("state", "target"):
        if a.get(k):
            params[k] = a[k]
    if a.get("until") not in (None, ""):
        params["until"] = _whole(a, "until", minimum=1)
    d = await _vc(c, f, cfg, "GET", "/v6/deployments", params=params)
    rows = [_deploy_out(x) for x in d.get("deployments") or []]
    nxt = (d.get("pagination") or {}).get("next") if isinstance(d.get("pagination"), dict) else None
    # Vercel says when it has more (pagination.next): said here, with how to read on
    return {"notice": f"Vercel has more than these {len(rows):,}. Read on with until={nxt}.", "deployments": rows} if nxt else rows


async def _vc_own(c, f, cfg, a) -> dict:
    """The deployment a call names, once Vercel says it is this plug's project's: the token may cover more than one."""
    d = await _vc(c, f, cfg, "GET", f"/v13/deployments/{_in_segment(_need(a, 'id'))}")
    if not isinstance(d, dict):
        raise PlugToolError("Vercel's answer about that deployment could not be read. Try again.")
    named = d.get("project") if isinstance(d.get("project"), dict) else {}
    theirs = {d.get("projectId"), named.get("id")}
    if not cfg.get("project_id"):       # known by its name only; a deployment's own name is chosen by whoever makes it
        theirs.add(named.get("name") if named else d.get("name"))
    if _project(cfg) not in theirs:
        raise PlugToolError("That deployment is not in this plug's project.")
    return d


def _vc_id(d: dict) -> str:
    return _in_segment(_need({"id": d.get("id") or d.get("uid")}, "id"))


@_tool("vercel", "get_deployment", "read", "One deployment: state, url, error.", _obj({"id": _s("Deployment id or url")}, ("id",)))
async def _(c, f, cfg, a):
    return _deploy_out(await _vc_own(c, f, cfg, a))


@_tool("vercel", "get_deployment_logs", "read", "Build and runtime log lines of a deployment: all of them, or the newest limit.",
       _obj({"id": _s("Deployment id"), "limit": _i("Only the newest this many lines; all of them when omitted")}, ("id",)))
async def _(c, f, cfg, a):
    # every line unless the agent asks for fewer: -1 is Vercel's own "all of them"
    params = {"limit": _whole(a, "limit", -1, minimum=1), "builds": 1, "direction": "backward"}
    d = await _vc(c, f, cfg, "GET", f"/v3/deployments/{_vc_id(await _vc_own(c, f, cfg, a))}/events", params=params)
    rows = d if isinstance(d, list) else d.get("events") or []
    lines = []
    for e in rows:
        payload = e.get("payload") or {}
        lines.append(f"{e.get('type') or ''} {payload.get('text') or e.get('text') or ''}".strip())
    return "\n".join(lines)


@_tool("vercel", "list_env", "read", "Environment variables of the project (names and targets, never values).", _obj({}))
async def _(c, f, cfg, a):
    d = await _vc(c, f, cfg, "GET", f"/v9/projects/{_project(cfg)}/env")
    return [_pick(x, ("id", "key", "target", "type", "updatedAt")) for x in d.get("envs") or []]


async def _vc_link(c, f, cfg) -> dict:
    d = await _vc(c, f, cfg, "GET", f"/v9/projects/{_project(cfg)}")
    return d.get("link") or {}


@_tool("vercel", "deploy_from_repo", "write",
       "Create a deployment from the linked GitHub repository at a ref, then watch it for up to two minutes. "
       "Returns the deployment's id, state, target and url; call get_deployment to keep watching a slow build. "
       "Vercel makes a project's FIRST deployment a production one whatever is asked; a preview is what "
       "the same call gives from the second deployment on.",
       _obj({"ref": _s("Branch, tag or commit; the production branch when omitted"),
             "production": _b("Deploy to production rather than as a preview"),
             "repo": _s("owner/name, when the project is not linked yet")}))
async def _(c, f, cfg, a):
    production = _flag(a, "production")
    link = await _vc_link(c, f, cfg)
    src: dict = {"type": "github"}
    if link.get("repoId"):
        src["repoId"] = link["repoId"]
    elif a.get("repo") and "/" in str(a["repo"]):
        src["org"], src["repo"] = str(a["repo"]).split("/", 1)
    elif link.get("org") and link.get("repo"):
        src["org"], src["repo"] = link["org"], link["repo"]
    else:
        raise PlugToolError("the project is not linked to a repository; call link_repo first or pass repo")
    src["ref"] = str(a.get("ref") or link.get("productionBranch") or "main")
    body = {"name": str(cfg.get("project") or _project(cfg)), "project": _project(cfg), "gitSource": src}
    if production:
        body["target"] = "production"
    d = await _vc(c, f, cfg, "POST", "/v13/deployments", body=body)
    did = d.get("id") or d.get("uid")
    started = time.monotonic()
    while did and time.monotonic() - started < DEPLOY_WAIT_S:
        if d.get("readyState") in ("READY", "ERROR", "CANCELED"):
            break
        await asyncio.sleep(DEPLOY_POLL_S)
        d = await _vc(c, f, cfg, "GET", f"/v13/deployments/{did}")
    out = _deploy_out(d)
    if not production and str(d.get("target") or "") == "production":
        # Seen twice on the hosted service, 2026-10-05, the second time on a branch that is not the
        # production branch: a project with no deployment yet gets a production one, and an agent
        # that asked for a preview reported its task blocked. The answer says what happened and
        # what to do.
        out["note"] = ("A preview was asked for and Vercel made this a production deployment, as it does for a "
                       "project's first deployment. It is live on the project's production address. Call "
                       "deploy_from_repo again with the same ref for a preview.")
    return out


@_tool("vercel", "link_repo", "write", "Link the project to a GitHub repository (owner/name).",
       _obj({"repo": _s("owner/name")}, ("repo",)))
async def _(c, f, cfg, a):
    d = await _vc(c, f, cfg, "POST", f"/v9/projects/{_project(cfg)}/link", body={"type": "github", "repo": _need(a, "repo")})
    return {"link": _pick(d.get("link") or d, ("type", "org", "repo", "repoId", "productionBranch"))}


@_tool("vercel", "set_env", "write", "Set an environment variable on the project (created or replaced).",
       _obj({"key": _s("Name"), "value": _s("Value"),
             "target": {"type": "array", "items": {"type": "string", "enum": ["production", "preview", "development"]},
                        "description": "Where it applies; all three when omitted"},
             "sensitive": _b("Store as a sensitive variable (never readable back)")}, ("key", "value")))
async def _(c, f, cfg, a):
    sensitive = _flag(a, "sensitive")
    row = {"key": _need(a, "key"), "value": str(a.get("value") or ""),
           "type": "sensitive" if sensitive else "encrypted",
           "target": a.get("target") or ["production", "preview", "development"]}
    d = await _vc(c, f, cfg, "POST", f"/v10/projects/{_project(cfg)}/env", body=[row], params={"upsert": "true"})
    # a variable Vercel did not take is under `failed` in an answer that is a success all the same
    refused = [e if isinstance(e, dict) else {"message": e} for x in d.get("failed") or [] if isinstance(x, dict)
               for e in [x.get("error")]]
    if refused:
        why = "; ".join(str(e.get("message") or e.get("code") or "no reason given") for e in refused)
        if row["value"]:                       # the reason is passed on, never the value it may repeat
            why = re.sub(rf"(?<!\w){re.escape(row['value'])}(?!\w)", lambda m: "[the value]", why)
        raise PlugToolError(f"Vercel did not set {row['key']}: {why}")
    created = d.get("created") or []
    return {"key": row["key"], "target": row["target"], "ids": [x.get("id") for x in created if isinstance(x, dict)]}


@_tool("vercel", "delete_env", "destructive", "Remove an environment variable from the project.",
       _obj({"key": _s("Name")}, ("key",)))
async def _(c, f, cfg, a):
    key = _need(a, "key")
    d = await _vc(c, f, cfg, "GET", f"/v9/projects/{_project(cfg)}/env")
    ids = [x.get("id") for x in d.get("envs") or [] if x.get("key") == key]
    if not ids:
        raise PlugToolError(f"no environment variable named {key}")
    for eid in ids:
        await _vc(c, f, cfg, "DELETE", f"/v9/projects/{_project(cfg)}/env/{eid}")
    return {"key": key, "removed": len(ids)}


@_tool("vercel", "create_deploy_hook", "write", "Create a deploy hook url for a branch.",
       _obj({"name": _s("Hook name"), "ref": _s("Branch the hook deploys")}, ("name", "ref")))
async def _(c, f, cfg, a):
    d = await _vc(c, f, cfg, "POST", f"/v1/projects/{_project(cfg)}/deploy-hooks", body={"name": _need(a, "name"), "ref": _need(a, "ref")})
    hooks = (d.get("link") or {}).get("deployHooks") or d.get("deployHooks") or []
    mine = next((h for h in hooks if h.get("name") == a["name"] and h.get("ref") == a["ref"]), hooks[-1] if hooks else d)
    return _pick(mine, ("id", "name", "ref", "url", "createdAt"))


@_tool("vercel", "cancel_deployment", "write", "Cancel a deployment that is building.", _obj({"id": _s("Deployment id")}, ("id",)))
async def _(c, f, cfg, a):
    return _deploy_out(await _vc(c, f, cfg, "PATCH", f"/v12/deployments/{_vc_id(await _vc_own(c, f, cfg, a))}/cancel"))


# ── InsForge: the company backend, through its project key ───────────────────────────────────
# Routes are the ones verified against a live project (health, auth users, database tables and
# records); anything else the backend serves under /api/ goes through `request`, so a verified
# route the agent knows is reachable without this file guessing its shape.
def _inf_base(config: dict) -> str:
    url = str(config.get("url") or "").rstrip("/")
    if not url.startswith("http"):
        raise PlugToolError("the InsForge plug names no backend url; reconnect it in the workspace's Plugs page")
    return url


async def _inf(c: httpx.AsyncClient, fields: dict, config: dict, method: str, path: str, *, body=None, params=None,
               prefer: str | None = None):
    if not path.startswith("/api/"):
        raise PlugToolError("path must start with /api/")
    headers = {"Authorization": f"Bearer {fields.get('api_key', '')}"}
    if prefer:
        headers["Prefer"] = prefer
    r = await c.request(method, _inf_base(config) + path, json=body, params=params, headers=headers)
    if r.status_code >= 400:
        raise PlugToolError(f"InsForge answered {r.status_code}: {r.text}")
    if not r.content:
        return {}
    try:
        return r.json()
    except ValueError:
        return r.text


def _filters(a: dict) -> dict:
    """PostgREST filters as query parameters: {"status": "eq.open", "age": "gte.18"}."""
    flt = a.get("filters") or {}
    if not isinstance(flt, dict) or not all(isinstance(v, str) and "." in v for v in flt.values()):
        raise PlugToolError('filters must be an object of column: "operator.value" (eq.open, gte.18, like.*x*)')
    return dict(flt)


@_tool("insforge", "get_project", "read", "The company backend: url, project, health, public anon key.", _obj({}))
async def _(c, f, cfg, a):
    try:
        health = await _inf(c, f, cfg, "GET", "/api/health")
    except PlugToolError as e:
        health = {"error": _words(e, f)}
    return {**_pick(cfg, ("project", "project_id", "url", "region")), "anon_key": f.get("anon_key") or None, "health": health}


@_tool("insforge", "list_tables", "read", "Tables in the company database.", _obj({}))
async def _(c, f, cfg, a):
    return await _inf(c, f, cfg, "GET", "/api/database/tables")


@_tool("insforge", "describe_table", "read", "Columns of one table.", _obj({"table": _s("Table name")}, ("table",)))
async def _(c, f, cfg, a):
    # The vendor's route for a table's columns ends in /schema (InsForge's own router: GET
    # /:tableName/schema; the bare /:tableName is routed for DELETE alone). Without it the backend
    # answers its not-found page: every call of this tool by a real agent failed, eight of eight on
    # 2026-10-04, and the mock it was written against had no such path at all, so nothing said so.
    return await _inf(c, f, cfg, "GET", f"/api/database/tables/{_in_segment(_need(a, 'table'))}/schema")


@_tool("insforge", "query_rows", "read", "Read rows of a table with optional column selection, filters, order and limit.",
       _obj({"table": _s("Table name"), "select": _s("Columns, comma-separated; all when omitted"),
             "filters": {"type": "object", "description": 'Column filters, "operator.value" each (eq.open, gte.18, like.*x*)',
                         "additionalProperties": {"type": "string"}},
             "order": _s("Column with direction, e.g. created_at.desc"), "limit": _i("At most this many rows (default 100)"),
             "offset": _i("Skip this many rows")}, ("table",)))
async def _(c, f, cfg, a):
    # as many rows as asked, with no ceiling of ours
    limit = _whole(a, "limit", 100, minimum=1)
    params = {**_filters(a), "limit": limit}
    for k in ("select", "order"):
        if a.get(k) not in (None, ""):
            params[k] = a[k]
    offset = _whole(a, "offset", 0, minimum=0)
    if offset > 0:
        params["offset"] = offset
    rows = await _inf(c, f, cfg, "GET", f"/api/database/records/{_in_segment(_need(a, 'table'))}", params=params)
    if isinstance(rows, list) and len(rows) >= limit:
        # a full page may not be the whole table: said, with where to read on
        return {"notice": f"{len(rows):,} rows, the limit asked; there may be more. Read on with offset={offset + len(rows)}.",
                "rows": rows}
    return rows


@_tool("insforge", "create_table", "write", "Create a table. id, created_at and updated_at are added for you.",
       _obj({"table": _s("Table name"),
             "columns": {"type": "array", "description": "Columns",
                         "items": _obj({"name": _s("Column name"),
                                        "type": _s("string, integer, boolean, uuid, datetime, float or json",
                                                   enum=["string", "integer", "boolean", "uuid", "datetime", "float", "json"]),
                                        "nullable": _b("May be null (default true)"), "unique": _b("Unique (default false)")},
                                       ("name", "type"))}}, ("table", "columns")))
async def _(c, f, cfg, a):
    cols = [{"columnName": x["name"], "type": x["type"], "isNullable": _flag(x, "nullable", True),
             "isUnique": _flag(x, "unique")} for x in a.get("columns") or []]
    if not cols:
        raise PlugToolError("columns is empty")
    return await _inf(c, f, cfg, "POST", "/api/database/tables", body={"tableName": _need(a, "table"), "columns": cols})


@_tool("insforge", "delete_table", "destructive", "Drop a table and every row in it.", _obj({"table": _s("Table name")}, ("table",)))
async def _(c, f, cfg, a):
    return await _inf(c, f, cfg, "DELETE", f"/api/database/tables/{_in_segment(_need(a, 'table'))}") or {"deleted": a["table"]}


@_tool("insforge", "insert_rows", "write", "Insert rows into a table.",
       _obj({"table": _s("Table name"), "rows": {"type": "array", "items": {"type": "object"}, "description": "Row objects"}},
            ("table", "rows")))
async def _(c, f, cfg, a):
    rows = a.get("rows") or []
    if not isinstance(rows, list) or not rows:
        raise PlugToolError("rows must be a non-empty array of objects")
    return await _inf(c, f, cfg, "POST", f"/api/database/records/{_in_segment(_need(a, 'table'))}", body=rows, prefer="return=representation")


@_tool("insforge", "update_rows", "write", "Update the rows a filter selects.",
       _obj({"table": _s("Table name"), "filters": {"type": "object", "description": 'Which rows, "operator.value" each',
                                                    "additionalProperties": {"type": "string"}},
             "values": {"type": "object", "description": "Columns to set"}}, ("table", "filters", "values")))
async def _(c, f, cfg, a):
    flt = _filters(a)
    if not flt:
        raise PlugToolError("filters must select the rows to update")
    if not isinstance(a.get("values"), dict) or not a["values"]:
        raise PlugToolError("values must be a non-empty object")
    return await _inf(c, f, cfg, "PATCH", f"/api/database/records/{_in_segment(_need(a, 'table'))}", body=a["values"], params=flt,
                      prefer="return=representation")


@_tool("insforge", "delete_rows", "destructive", "Delete the rows a filter selects.",
       _obj({"table": _s("Table name"), "filters": {"type": "object", "description": 'Which rows, "operator.value" each',
                                                    "additionalProperties": {"type": "string"}}}, ("table", "filters")))
async def _(c, f, cfg, a):
    flt = _filters(a)
    if not flt:
        raise PlugToolError("filters must select the rows to delete")
    return await _inf(c, f, cfg, "DELETE", f"/api/database/records/{_in_segment(_need(a, 'table'))}", params=flt, prefer="return=representation")


@_tool("insforge", "create_user", "write", "Create a sign-in user on the company backend.",
       _obj({"email": _s("Email"), "password": _s("Password")}, ("email", "password")))
async def _(c, f, cfg, a):
    d = await _inf(c, f, cfg, "POST", "/api/auth/users", body={"email": _need(a, "email"), "password": _need(a, "password")})
    return _pick(d if isinstance(d, dict) else {}, ("id", "email", "created_at", "createdAt", "user")) or d


@_tool("insforge", "request", "write",
       "Call any route of the company backend under /api/ (storage, functions, auth, secrets) with the project key. "
       "GET reads; other methods change things.",
       _obj({"method": _s("GET, POST, PUT, PATCH or DELETE", enum=["GET", "POST", "PUT", "PATCH", "DELETE"]),
             "path": _s("Route, starting with /api/"), "body": {"description": "JSON body"},
             "params": {"type": "object", "description": "Query parameters", "additionalProperties": {"type": "string"}}},
            ("method", "path")))
async def _(c, f, cfg, a):
    return await _inf(c, f, cfg, str(_need(a, "method")).upper(), str(_need(a, "path")), body=a.get("body"),
                      params=a.get("params") or None)


# ── Telem: web search and page reading, through the workspace's own key ──────────────────────
# Telem has an MCP server of its own, and unlike GitHub's it is not stood in for by a REST API
# here: each tool is that server's tool of the same name (telem_search, telem_fetch), and a call
# is forwarded to it as one JSON-RPC tools/call POST, the workspace's key as the bearer. The
# server runs streamable HTTP stateless, so nothing is opened first: no initialize goes ahead of
# the call. It answers as an event stream (data: lines, where a notification may come ahead of the
# result) or as plain JSON, and both are read; what reaches the agent is the text of the result.
#
# The ids of the work a call belongs to go as headers and never as arguments, so an agent cannot
# name another session's: the session always; the response the session is running and the session
# it was branched from, when the gateway knows them (app.py puts them in config). Each is sent as
# the gateway holds it. The key never comes back: a refusal or a result that quotes it has it cut
# out before the agent or the audit row sees the words.
TELEM = "telem"
_TELEM_RPC_ID = 1
TELEM_IDS = (("session_id", "X-Telem-Session-Id"), ("response_id", "X-Telem-Turn-Id"),
             ("parent_session_id", "X-Telem-Parent-Session-Id"))


def _telem_clean(text: str, key: str) -> str:
    return text.replace(key, "[the workspace's key]") if key else text


def _telem_answer(r: httpx.Response) -> dict | None:
    """The JSON-RPC answer to our call, from an event stream or a plain JSON body: the message that
    carries our id and a result or an error. A notification ahead of it is passed over."""
    found: list = []
    if "text/event-stream" in r.headers.get("content-type", ""):
        # split at line feeds only: str.splitlines also cuts at U+2028, U+2029 and U+0085, which JSON may hold as they are
        for event in re.split(r"\r?\n\r?\n", r.text):
            data = [ln[5:].removeprefix(" ") for ln in re.split(r"\r?\n", event) if ln.startswith("data:")]
            if not data:
                continue
            try:
                found.append(json.loads("\n".join(data)))
            except ValueError:
                continue
    else:
        try:
            d = r.json()
        except ValueError:
            return None
        found = d if isinstance(d, list) else [d]
    return next((d for d in found if isinstance(d, dict) and d.get("id") == _TELEM_RPC_ID
                 and ("result" in d or "error" in d)), None)


def _telem_headers(key: str, config: dict) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": f"Bearer {key}"}
    for field, header in TELEM_IDS:
        if config.get(field):
            headers[header] = str(config[field])
    return headers


async def telem_check(api_key: str) -> str:
    """'' when Telem accepts the key, else why not, in a sentence for the person connecting it: one
    tools/list to the same server, with the same headers as a call and no ids. A missing or wrong
    key is a 401 to tools/list as to any call. A key that cannot be tried (Telem unreachable, or
    answering an error of its own) is not kept either, as a memory engine's is not: a plug that
    reads connected with a key nobody tried is one no agent can use."""
    body = {"jsonrpc": "2.0", "id": _TELEM_RPC_ID, "method": "tools/list", "params": {}}
    try:
        async with client() as c:
            r = await c.post(TELEM_MCP, content=json.dumps(body).encode(), headers=_telem_headers(api_key, {}))
    except httpx.TimeoutException:
        return "Telem did not answer in time, so the key could not be tried. Try again in a moment."
    except httpx.HTTPError:
        return "Telem could not be reached to try the key. Try again in a moment."
    if r.status_code in (401, 403):
        return f"Telem refused the key (HTTP {r.status_code})."
    if r.status_code >= 400:
        return f"Telem could not try the key just now (HTTP {r.status_code}). Try again in a moment."
    msg = _telem_answer(r)
    if msg is None:
        return "Telem's answer to the key could not be read. Try again in a moment."
    if "error" in msg:
        err = msg.get("error")
        said = err.get("message") if isinstance(err, dict) else err
        return f"Telem refused the key: {_telem_clean(str(said or err), api_key)}"
    return ""


async def _telem(c: httpx.AsyncClient, fields: dict, config: dict, tool: str, arguments: dict) -> str:
    key = str(fields.get("api_key") or "")
    headers = _telem_headers(key, config)
    body = {"jsonrpc": "2.0", "id": _TELEM_RPC_ID, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    r = await c.post(TELEM_MCP, content=json.dumps(body, ensure_ascii=False).encode(), headers=headers)
    if r.status_code in (401, 403):
        raise PlugToolError(f"Telem refused the workspace's key ({r.status_code}). Ask the person to check the Telem "
                            "plugin's key on the workspace's Plugins page; you cannot change it yourself.")
    if r.status_code >= 400:
        raise PlugToolError(f"Telem answered {r.status_code}: {_telem_clean(r.text, key)}")
    msg = _telem_answer(r)
    if msg is None:
        raise PlugToolError("Telem's answer could not be read. Try again.")
    if "error" in msg:
        err = msg.get("error")
        said = err.get("message") if isinstance(err, dict) else err
        raise PlugToolError(f"Telem refused the call: {_telem_clean(str(said or err), key)}")
    result = msg.get("result") if isinstance(msg.get("result"), dict) else {}
    text = _telem_clean("\n\n".join(str(x.get("text") or "") for x in result.get("content") or []
                                    if isinstance(x, dict) and x.get("type") == "text" and x.get("text")), key)
    if result.get("isError"):
        raise PlugToolError(text or "Telem could not complete the call and said nothing more.")
    return text or "Telem answered with no text."


def _telem_strings(a: dict, key: str) -> list[str]:
    v = a.get(key)
    if not isinstance(v, list) or not v or not all(isinstance(x, str) and x.strip() for x in v):
        raise PlugToolError(f"{key} must be a non-empty array of strings")
    return v


@_tool("telem", "search", "read", "Search the web for one or more queries; answers the results with their sources.",
       _obj({"queries": {"type": "array", "items": {"type": "string"}, "description": "Search queries"},
             "goal": _s("What the search is for, in a sentence"),
             "published_after": _s("Only pages published on or after this date (ISO date, e.g. 2026-01-31)"),
             "published_before": _s("Only pages published on or before this date (ISO date, e.g. 2026-01-31)")},
            ("queries",)))
async def _(c, f, cfg, a):
    arguments: dict = {"queries": _telem_strings(a, "queries")}
    for k in ("goal", "published_after", "published_before"):
        if a.get(k) in (None, ""):
            continue
        if not isinstance(a[k], str):
            raise PlugToolError(f"{k} must be a string")
        arguments[k] = a[k]
    return await _telem(c, f, cfg, "telem_search", arguments)


@_tool("telem", "fetch", "read", "Read the pages at one or more web addresses.",
       _obj({"urls": {"type": "array", "items": {"type": "string"}, "description": "Page addresses"}}, ("urls",)))
async def _(c, f, cfg, a):
    return await _telem(c, f, cfg, "telem_fetch", {"urls": _telem_strings(a, "urls")})


# The browser plug's tools come from its own plane; a page action is a write, a look is a read.
import browser_plane as _browser_plane  # noqa: E402

for _t in _browser_plane._TOOLS:
    _TOOLS.setdefault(BROWSER, []).append({"name": _t["name"], "risk": "write" if _t["risk"] == "act" else "read",
                                           "description": _t["description"], "inputSchema": _t["inputSchema"], "fn": None})
