# Rohlík from a shopping list

Turns a shopping list into a cart at [Rohlik.cz](https://www.rohlik.cz), a Czech online supermarket. For each item it finds up to three products with different prices, you swipe to choose, and one button puts them into your cart. A web app made for the phone. The interface is in Czech.

![Items of the shopping list with the variants to choose from](screenshot.png)

*The pictures show made-up products.*

This is a private project, not connected with Rohlík. It talks only to the shop's [official MCP server](https://www.rohlik.cz/mcp-docs) and **never places an order**: you do that yourself at rohlik.cz.

## What it does

- Reads the open tasks in the group `Nákup` of the [todo](https://github.com/kotenjan/todo) app, for example "tea" or "flour: 1 kg".
- Offers the closest products that are in stock, and how many packages cover the amount.
- Remembers what it put into the cart, so a second tap adds nothing twice and leaves alone what you added yourself.

## How it works

A Python program without any packages searches the shop. Claude (Claude Code without a screen, `claude -p`, without any tools) only picks from the products found. The shop returns at most five products for one search, so when fewer than three fit, the app searches once more in other words. Prices and stock are looked up again after 12 hours, and what you have chosen stays chosen while it is in stock.

## What you need

- Python 3.12 or newer. The app needs no packages.
- [Claude Code](https://code.claude.com/docs) on the same computer, logged in with `claude auth login`. The app uses up the limits of your Claude plan.
- The [todo](https://github.com/kotenjan/todo) app on the same computer.
- An account at Rohlik.cz.

## Run it

```sh
git clone https://github.com/kotenjan/rohlik
cd rohlik
OWNER=me python3 app.py
```

The app then listens at `http://127.0.0.1:8771`, only for the computer it runs on, and **lets in only you.** Put a reverse proxy with HTTPS and a login in front of it. The proxy says in the header `Remote-User` who has logged in, and the app refuses everybody but `OWNER`. The proxy has to set this header itself and drop one that comes from outside.

## Settings

| Variable | Meaning |
|---|---|
| `OWNER` | Your user name, as the proxy sends it. |
| `USER_HEADER` | Optional: another name of the header, `Remote-User` when left out. |
| `ORIGIN` | Optional: the address at which you open the app, for the link shown after the login to the shop. |

## Log in to the shop

The shop lets a program return only to `localhost`. When the browser runs on another device than the app, the login therefore ends on a page that does not load; copy its address into the app and it works too. The app never sees your password.

## Where your data is

Next to the app: `login.json` (access to your shop account, readable only by the user the app runs as), `rohlik.json` (products found) and `cart.json` (what the app put into the cart). Git ignores all of them.

## Tests

```sh
for t in test_*.py; do python3 "$t" || break; done
```

They need no network, no Claude and no account.

## Sister apps

[calendar-chat](https://github.com/kotenjan/calendar-chat) · [todo](https://github.com/kotenjan/todo) · [finance](https://github.com/kotenjan/finance) · [recipes](https://github.com/kotenjan/recipes) · [rohlik](https://github.com/kotenjan/rohlik) · [terminal](https://github.com/kotenjan/terminal)
