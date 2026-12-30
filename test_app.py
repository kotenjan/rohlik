"""Run: python3 test_app.py. Everything goes to a pretended Rohlík on this computer, never to the real one."""
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("OWNER", "me")
import app
import shop

tmp = Path(tempfile.mkdtemp())
app.STORE, app.MINE, shop.STORE = tmp / "rohlik.json", tmp / "cart.json", tmp / "login.json"  # never the real files
app.found = {}


class Rohlik(BaseHTTPRequestHandler):
    """The login and the MCP server; answers as an event stream or as plain JSON."""
    refresh, access, asked, cart, broken, stream = "r0", "a0", [], {}, set(), True
    goods = {}  # keyword -> products

    def log_message(self, *_):
        pass

    def reply(self, code, body, kind="application/json", **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        me, raw = Rohlik, self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/connect/register":
            me.asked.append(json.loads(raw))
            return self.reply(201, {"client_id": "c1", "client_secret": "s1"})
        if self.path == "/oauth2/token":
            form = {k: v[0] for k, v in parse_qs(raw).items()}
            me.asked.append(form)
            if form["grant_type"] == "refresh_token" and form["refresh_token"] != me.refresh:
                return self.reply(400, {"error": "invalid_grant"})
            me.refresh, me.access = me.refresh + "+", me.access + "+"  # each works only once
            return self.reply(200, {"access_token": me.access, "refresh_token": me.refresh, "expires_in": 300})
        if self.headers["Authorization"] != "Bearer " + me.access:
            return self.reply(401, {"error": "invalid_token"})
        m = json.loads(raw)
        if m["method"] == "initialize":
            return self.reply(200, {"jsonrpc": "2.0", "id": m["id"], "result": {}}, **{"Mcp-Session-Id": "s"})
        assert self.headers["Mcp-Session-Id"] == "s"
        if "id" not in m:
            return self.reply(202, b"")
        me.asked.append(m["params"])
        out = self.tool(m["params"]["name"], m["params"]["arguments"])
        answer = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": out})
        if me.stream:
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
            return self.reply(200, f"event: message\ndata: {note}\n\nevent: message\ndata: {answer}\n\n".encode(), "text/event-stream")
        self.reply(200, answer.encode())

    def tool(self, name, args):
        me = Rohlik
        if name == "batch_search_products":
            assert len(args["queries"]) <= 4
            data = {"result": {"success": True, "results": [{"query": q, "success": True, "products": [
                {k: v for k, v in p.items() if k in ("productId", *q["include_fields"])} for p in me.goods.get(q["keyword"], [])]} for q in args["queries"]]}}
        elif name == "add_items_to_cart":
            for i in args["items"]:
                if i["productId"] not in me.broken:
                    me.cart[i["productId"]] = me.cart.get(i["productId"], 0) + i["quantity"]
            data = {"success": not me.broken, "message": "sold out"}
        elif name == "update_cart_item":
            me.cart[args["product_id"]] = args["quantity"]
            me.cart = {p: n for p, n in me.cart.items() if n}
            data = {"success": True}
        elif name == "get_cart":
            data = {"result": {"status": 200, "success": True, "data": {"items": {str(p): {"productId": p, "quantity": n} for p, n in me.cart.items()}}}}
        else:
            return {"isError": True, "content": [{"type": "text", "text": "no such tool"}]}
        return {"content": [{"type": "text", "text": json.dumps(data)}], **({"structuredContent": data} if me.stream else {})}


def goods(*prices, start=1, stock=True):
    return [{"productId": start + i, "productName": f"zboží {start + i}", "price": p, "textualAmount": "500 g", "inStock": stock, "favourite": False, "imgPath": "/1.jpg"} for i, p in enumerate(prices)]


def fails(kind, what, *args):
    try:
        what(*args)
    except kind as e:
        return str(e)
    raise AssertionError(f"{what.__name__} did not raise {kind.__name__}")


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 0), Rohlik)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shop.LOGIN = f"http://127.0.0.1:{server.server_port}"
    shop.MCP = shop.LOGIN + "/mcp"

    # login: only a return that this app asked for counts, and only once
    assert not shop.connected()
    fails(shop.LoginNeeded, shop.start)
    asked = {k: v[0] for k, v in parse_qs(urlsplit(shop.begin()).query).items()}
    assert Rohlik.asked[-1]["redirect_uris"] == [shop.REDIRECT] == [asked["redirect_uri"]]
    assert "nezačalo" in fails(RuntimeError, shop.finish, "state=other&code=x")
    shop.finish(f"state={asked['state']}&code=x")
    assert shop.connected() and shop.STORE.stat().st_mode & 0o777 == 0o600
    fails(RuntimeError, shop.finish, f"state={asked['state']}&code=x")
    shop.begin()
    first = next(iter(shop.pending))
    shop.begin()
    assert len(shop.pending) == 2 and "access_denied" in fails(RuntimeError, shop.finish, f"state={first}&error=access_denied"), "a second attempt does not cancel the first"
    assert app.login(shop.finish, "")[1].startswith("Přihlášení nezačalo") and app.login(shop.begin)[1] is None

    # tokens: a valid one is kept, an expired or withdrawn one is renewed once, and a dead login asks for a new one
    assert shop.token() == "a0+" and shop.start() == ("a0+", "s")
    shop.save({**shop.stored(), "until": 0})
    assert shop.token() == "a0++" and shop.stored()["refresh_token"] == "r0++"
    Rohlik.access = "a1"
    assert shop.start()[0] == "a1+", "a withdrawn token is renewed"
    shop.save({**shop.stored(), "until": 0, "refresh_token": "old"})
    fails(shop.LoginNeeded, shop.start)
    assert not shop.connected()
    shop.save({"client_id": "c1", "client_secret": "s1", "access_token": Rohlik.access, "refresh_token": Rohlik.refresh, "until": time.time() + 99})

    # both kinds of answers, and a refusal
    for Rohlik.stream in (False, True):
        assert shop.call(shop.start(), "get_cart", {})["data"] == {"items": {}}
        assert fails(shop.Refused, shop.call, shop.start(), "nothing", {}) == "no such tool"

    # variants: only what the shop offered, each price once, from the cheapest; the closest one is picked
    offer = {p["productId"]: app.product(p) for p in goods(30, 10, 30, 20, 40)}
    got = app.checked([{"id": n, "count": c} for n, c in ((1, 2), (3, 1), (99, 1), (2, 0), (4, 99), (5, 1))], offer)
    assert got["pick"] == 1 and [(v["id"], v["price"], v["count"]) for v in got["variants"]] == [(2, 10, 1), (4, 20, 50), (1, 30, 2)]
    assert app.checked([{"id": 99, "count": 1}], offer) == {"pick": None, "variants": []}

    # search: the amount is not searched for, what does not fit is tried again in other words, sold out goods are left out
    Rohlik.goods = {"čaj": goods(20, 30), "konvice": goods(5, start=20), "skleněná konvice": goods(300, start=30), "svíčky": goods(9, start=40, stock=False), "xyz": []}
    shopping, prompts = ["čaj: 200 g", "konvice", "svíčky", "xyz", "deka"], []

    def answer(prompt):
        prompts.append(prompt)
        return {"items": [{"n": i["n"], "variants": [{"id": o["id"], "count": 2} for o in i["offers"] if o["id"] != 20],
                           **({"search": ["skleněná konvice"]} if any(o["id"] == 20 for o in i["offers"]) else {})} for i in prompt]}

    app.claude, app.wanted = answer, lambda: list(shopping)

    def searched():
        app.running.acquire()
        app.search()
        assert not app.running.locked()
        return {t: [(v["id"], v["count"]) for v in i["variants"]] for t, i in app.found.items()}

    assert searched() == {"čaj: 200 g": [(1, 2), (2, 2)], "konvice": [(30, 2)], "svíčky": [], "xyz": [], "deka": []}
    assert len(prompts) == 2 and [i["item"] for i in prompts[1]] == ["konvice"] and "image" not in prompts[0][0]["offers"][0]
    assert not app.missing(shopping) and json.loads(app.STORE.read_text()) == app.found

    # the shop gives only a few products per search: an item with fewer than 3 variants is searched for in more words and picked from all that was found
    Rohlik.goods |= {"hrnek": goods(50, 60, start=50), "šálek": goods(50, 70, start=51), "hrníček": goods(80, start=60)}
    tried = []

    def picky(prompt):
        tried.append(prompt)
        return {"items": [{"n": i["n"], "variants": [{"id": o["id"], "count": 1} for o in i["offers"] if o["id"] != 50][:3], "search": ["šálek", "hrníček"]} for i in prompt]}

    app.claude, now = picky, shopping[:]
    shopping[:] = ["hrnek"]
    assert searched() == {"hrnek": [(51, 1), (52, 1), (60, 1)]}
    assert [[o["id"] for o in p[0]["offers"]] for p in tried] == [[50, 51], [50, 51, 52, 60]]
    Rohlik.goods["zboží 60"] = goods(85, start=60)
    app.choose([{"title": "hrnek", "id": 60, "count": 3}])
    app.found["hrnek"]["at"] = 0
    app.claude = lambda prompt: {"items": [{"n": 0, "variants": [{"id": 51, "count": 1}]}]}
    assert searched() == {"hrnek": [(51, 1), (60, 3)]} and app.found["hrnek"]["pick"] == 60, "the chosen variant stays even if Claude would pick others now"
    Rohlik.goods["zboží 60"], app.found["hrnek"]["at"] = goods(85, start=60, stock=False), 0
    assert searched() == {"hrnek": [(51, 1)]} and app.found["hrnek"]["pick"] == 51, "until it is sold out"
    app.found.clear()
    app.claude = lambda prompt: {"items": [{"n": 0, "variants": [{"id": 51, "count": 1}] if len(prompt[0]["offers"]) == 2 else [], "search": ["šálek"]}]}
    assert searched() == {"hrnek": [(51, 1)]}, "a worse second answer does not take away what was found"
    app.claude, shopping[:] = answer, now
    app.found.clear()
    searched()

    # the user's choice stays when the prices are looked up again, and what left the list is forgotten
    assert app.found["konvice"]["variants"][0]["image"].endswith("cdn.rohlik.cz/1.jpg")
    assert app.choose([{"title": "čaj: 200 g", "id": 2, "count": 0}, {"title": "gone", "id": 1, "count": 1}, {"title": "konvice", "id": 1, "count": 1}])[0] == {1: 0, 2: 0, 30: 0}
    assert app.choose([{"title": "konvice", "id": 30, "count": 2}, {"title": "konvice", "id": 30, "count": 2}]) == ({30: 4}, {30: "zboží 30"}), "the same goods add up"
    for bad in (-1, 51, "2", True, 1.5):
        fails(ValueError, app.choose, [{"title": "konvice", "id": 30, "count": bad}])
    shopping.remove("xyz")
    app.found["čaj: 200 g"]["at"] = 0
    Rohlik.goods["čaj"] = goods(20, 35)
    assert searched()["čaj: 200 g"] == [(1, 2), (2, 0)] and "xyz" not in app.found
    assert app.found["čaj: 200 g"]["pick"] == 2 and app.found["čaj: 200 g"]["variants"][1]["price"] == 35

    # a failed search ends with a reason
    def broken(prompt):
        raise app.claude_why.Unavailable("Limit.")

    app.claude = broken
    shopping.append("nové")
    searched()
    assert app.problem == "Limit."

    # cart: only what is missing is added, a second tap changes nothing
    names = {1: "čaj", 2: "lepší čaj", 30: "konvice"}

    def tap(**need):
        before = len(Rohlik.asked)
        left_out = app.fill_cart({int(p[1:]): n for p, n in need.items()}, names)
        return left_out, dict(Rohlik.cart), [a["name"] for a in Rohlik.asked[before:] if a["name"] != "get_cart"]

    Rohlik.cart = {1: 1, 7: 5}  # the user's own
    assert tap(_1=3, _2=0, _30=1) == ([], {1: 3, 7: 5, 30: 1}, ["add_items_to_cart"])
    assert tap(_1=3, _2=0, _30=1) == ([], {1: 3, 7: 5, 30: 1}, [])
    # a changed variant or count takes back what the app put there, never the user's own; what left the list stays
    assert tap(_1=0, _2=2) == ([], {1: 1, 2: 2, 7: 5, 30: 1}, ["update_cart_item", "add_items_to_cart"])
    assert tap(_1=0, _2=1)[1] == {1: 1, 2: 1, 7: 5, 30: 1}
    # after the order the cart is empty and the same tap fills it again
    Rohlik.cart = {}
    assert tap(_1=0, _2=1)[1] == {2: 1} and tap(_1=0, _2=0)[1] == {}
    # what the shop did not add is named, the rest is there
    Rohlik.broken = {30}
    assert tap(_1=1, _30=1)[:2] == (["konvice"], {1: 1})
    print("ok")
