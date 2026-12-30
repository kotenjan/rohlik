"""Talks to Rohlík's official MCP server with the user's own login (OAuth). Docs: https://www.rohlik.cz/mcp-docs

The terms of the shop forbid reading its web pages by a program, so everything goes through this server.
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen

STORE = Path(__file__).with_name("login.json")  # secret: client and tokens
# Rohlík lets a program return only to localhost. When the browser is on another device, the user pastes the address where it ended into the app.
REDIRECT = "http://localhost:8771/login/done"
MCP, LOGIN = "https://mcp.rohlik.cz/mcp", "https://identity.rohlik.cz"
SCOPE, VERSION = "openid email roles", "2025-06-18"
AGENT = "shopping-app/1.0"
pending = {}  # state: what finish() needs; more than one, because the user may try again before the first attempt ends
renewing = threading.Lock()  # a refresh token may work only once, so two threads must not use it at the same time


class LoginNeeded(Exception):
    """Nobody is logged in, or Rohlík no longer accepts the login."""


class Refused(Exception):
    """Rohlík understood the call and said no."""


def stored():
    try:
        return json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}


def save(login):
    part = STORE.with_suffix(".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
        json.dump(login, f)
    os.replace(part, STORE)


def connected():
    login = stored()
    return bool(login.get("refresh_token")) or time.time() < login.get("until", 0)


def post(url, body, headers):
    """(HTTP status, parsed answer)"""
    try:
        with urlopen(Request(url, body, {"User-Agent": AGENT, "Accept": "application/json", **headers}), timeout=30) as r:
            return r.status, json.loads(r.read())
    except HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


def tokens(login, form):
    """Asks for tokens and saves them; returns (HTTP status, answer)."""
    client = {k: login[k] for k in ("client_id", "client_secret") if login.get(k)}
    status, answer = post(LOGIN + "/oauth2/token", urlencode({**client, "resource": MCP, **form}).encode(), {})
    if status == 200:
        save({**client, "refresh_token": answer.get("refresh_token") or login.get("refresh_token"),
              "access_token": answer["access_token"], "until": time.time() + answer.get("expires_in", 300) - 60})
    return status, answer


def token(renew=False):
    with renewing:
        login = stored()
        if not renew and time.time() < login.get("until", 0):
            return login["access_token"]
        if not login.get("refresh_token"):
            raise LoginNeeded
        status, answer = tokens(login, {"grant_type": "refresh_token", "refresh_token": login["refresh_token"]})
        if status == 200:
            return answer["access_token"]
        if answer.get("error") in ("invalid_grant", "invalid_client"):  # expired or withdrawn
            save({})
            raise LoginNeeded
        raise OSError(f"no token: {status} {answer.get('error')}")


def begin():
    """Registers this app and returns the address where the user logs in."""
    status, client = post(LOGIN + "/connect/register", json.dumps({
        "client_name": "Nákupní seznam", "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "client_secret_post", "scope": SCOPE}).encode(), {"Content-Type": "application/json"})
    if status not in (200, 201):
        raise OSError(f"not registered: {status} {client.get('error')} {client.get('error_description')}")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    pending[state] = {"client_id": client["client_id"], "client_secret": client.get("client_secret"), "code_verifier": verifier}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return LOGIN + "/oauth2/authorize?" + urlencode({
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT, "scope": SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})


def finish(query):
    """Handles the return from the login page. Raises RuntimeError with a message for the user."""
    given = {k: v[0] for k, v in parse_qs(query).items()}
    asked = pending.pop(given.get("state"), None)
    if not asked:
        raise RuntimeError("Přihlášení nezačalo v téhle appce nebo mezitím vypršelo.")
    if "code" not in given:
        raise RuntimeError("Rohlík přístup nepovolil: " + given.get("error", "neznámý důvod")[:100])
    status, answer = tokens(asked, {"grant_type": "authorization_code", "code": given["code"], "redirect_uri": REDIRECT, "code_verifier": asked["code_verifier"]})
    if status != 200:
        raise RuntimeError("Rohlík přihlášení nepřijal: " + str(answer.get("error_description") or answer.get("error") or status)[:200])


def send(bearer, session, message):
    """Sends one JSON-RPC message; returns (session id, its result). A notification has no result."""
    headers = {"Authorization": "Bearer " + bearer, "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": VERSION, "User-Agent": AGENT, **({"Mcp-Session-Id": session} if session else {})}
    with urlopen(Request(MCP, json.dumps({"jsonrpc": "2.0", **message}).encode(), headers), timeout=60) as r:
        session = r.headers.get("Mcp-Session-Id") or session
        if "id" not in message:
            return session, None
        stream = r.headers.get_content_type() == "text/event-stream"
        for line in r if stream else [r.read()]:  # a stream may carry other messages before the answer
            if stream and not line.startswith(b"data:"):
                continue
            answer = json.loads(line[5:] if stream else line)
            if answer.get("id") == message["id"]:
                if "error" in answer:
                    raise Refused(str(answer["error"].get("message"))[:300])
                return session, answer["result"]
    raise OSError("the answer did not come")


def start():
    """Opens a session with the MCP server, for call()."""
    hello = {"id": 1, "method": "initialize", "params": {"protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "shopping-list", "version": "1.0"}}}
    for renew in (False, True):
        bearer = token(renew)
        try:
            session, _ = send(bearer, None, hello)
        except HTTPError as e:
            if e.code != 401:
                raise
            continue
        send(bearer, session, {"method": "notifications/initialized"})
        return bearer, session
    save({})
    raise LoginNeeded


def call(opened, tool, args):
    """The answer of one tool, in the form that tools/list describes."""
    _, result = send(*opened, {"id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    text = "".join(c.get("text", "") for c in result.get("content", []))
    if result.get("isError"):
        raise Refused(text[:300])
    answer = result.get("structuredContent") or json.loads(text or "{}")
    answer = answer.get("result", answer)  # most tools wrap it
    if answer.get("success") is False:
        raise Refused(str(answer.get("message") or answer.get("error"))[:300])
    return answer
