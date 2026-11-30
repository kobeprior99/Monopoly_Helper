#!/usr/bin/env python3
"""
Monopoly Bank: a phone-friendly banking helper for family game night.

Run:   python3 monopoly_bank.py            (no installs needed, Python 3.8+)
Then:  everyone on the same Wi-Fi opens the http://<your-ip>:8000 address it prints.
Options: python3 monopoly_bank.py --port 9000
         python3 monopoly_bank.py --reset-password secret
         (require a password to reset the game)
"""

import argparse
import hmac
import json
import os
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START_MONEY = 1500
PASS_GO = 200
LAND_GO = 400
TAX_RATE = 0.10
TAX_CAP = 300

lock = threading.Lock()
G = {"players": {}, "pot": 0, "log": [], "history": [], "seq": 0, "events": []}
RESET_PASSWORD = ""  # set with --reset-password or the MONOPOLY_RESET_PASSWORD env var


def fmt(n):
    return f"${n:,}"


def add_log(msg, d=None):
    G["log"].append({"t": time.strftime("%H:%M"), "msg": msg, "d": d})
    del G["log"][:-60]


def public_state():
    return {
        "players": [
            {"id": pid, "name": p["name"], "balance": p["balance"]}
            for pid, p in G["players"].items()
        ],
        "pot": G["pot"],
        "seq": G["seq"],
        "events": G["events"][-20:],
        "log": G["log"][-30:][::-1],
        "start": START_MONEY,
        "go": PASS_GO,
        "landgo": LAND_GO,
        "taxcap": TAX_CAP,
        "reset_locked": bool(RESET_PASSWORD),
    }


def apply_deltas(deltas, sign=1):
    for k, d in deltas.items():
        if k == "pot":
            G["pot"] += sign * d
        elif k in G["players"]:
            G["players"][k]["balance"] += sign * d


def join(name):
    name = " ".join(str(name).split())[:20]
    if not name:
        raise ValueError("Enter a name to join.")
    for pid, p in G["players"].items():
        if p["name"].lower() == name.lower():
            return pid  # same name rejoins the same account
    pid = uuid.uuid4().hex[:8]
    G["players"][pid] = {"name": name, "balance": START_MONEY}
    add_log(f"{name} joined with {fmt(START_MONEY)}")
    return pid


def parse_amount(raw):
    try:
        amt = int(float(raw))
    except (TypeError, ValueError):
        raise ValueError("Enter an amount.")
    if amt <= 0:
        raise ValueError("Amount must be more than $0.")
    if amt > 1_000_000:
        raise ValueError("That amount is too large.")
    return amt


def act(pid, kind, raw_amount=None, to=None):
    me = G["players"].get(pid)
    if not me:
        raise ValueError("You are not in this game. Rejoin with your name.")
    name = me["name"]

    if kind == "undo":
        for i in range(len(G["history"]) - 1, -1, -1):
            if G["history"][i]["by"] == pid:
                e = G["history"].pop(i)
                apply_deltas(e["deltas"], -1)
                add_log(f"{name} undid: {e['msg']}", -e["deltas"].get(pid, 0))
                return
        raise ValueError("Nothing to undo.")

    if kind == "go":
        deltas, msg = {pid: PASS_GO}, f"{name} passed Go +{fmt(PASS_GO)}"
    elif kind == "landgo":
        deltas, msg = {pid: LAND_GO}, f"{name} landed on Go +{fmt(LAND_GO)}"
    elif kind == "tax":
        amt = max(0, min(round(me["balance"] * TAX_RATE), TAX_CAP))
        deltas = {pid: -amt, "pot": amt}
        msg = f"{name} paid income tax {fmt(amt)} to Free Parking"
    elif kind == "parking":
        amt = G["pot"]
        if amt <= 0:
            raise ValueError("Free Parking is empty.")
        deltas = {pid: amt, "pot": -amt}
        msg = f"{name} landed on Free Parking and collected {fmt(amt)}"
    elif kind == "bank":
        amt = parse_amount(raw_amount)
        deltas, msg = {pid: -amt}, f"{name} paid the bank {fmt(amt)}"
    elif kind == "collect":
        amt = parse_amount(raw_amount)
        deltas, msg = {pid: amt}, f"{name} collected {fmt(amt)} from the bank"
    elif kind == "pot":
        amt = parse_amount(raw_amount)
        deltas = {pid: -amt, "pot": amt}
        msg = f"{name} paid {fmt(amt)} to Free Parking"
    elif kind == "player":
        amt = parse_amount(raw_amount)
        other = G["players"].get(to)
        if not other or to == pid:
            raise ValueError("Pick another player to pay.")
        deltas = {pid: -amt, to: amt}
        msg = f"{name} paid {other['name']} {fmt(amt)}"
    elif kind == "everyone":
        amt = parse_amount(raw_amount)
        others = [k for k in G["players"] if k != pid]
        if not others:
            raise ValueError("No other players to pay.")
        deltas = {pid: -amt * len(others)}
        for k in others:
            deltas[k] = amt
        msg = f"{name} paid everyone {fmt(amt)} ({fmt(amt * len(others))} total)"

    else:
        raise ValueError("Unknown action.")

    if deltas.get(pid, 0) < 0 and me["balance"] + deltas[pid] < 0:
        raise ValueError(f"Not enough money. You have {fmt(me['balance'])}.")

    apply_deltas(deltas)
    G["history"].append({"by": pid, "deltas": deltas, "msg": msg})
    del G["history"][:-200]
    add_log(msg, deltas.get(pid, 0))

    # who hears what: money in = "good" for the receiver,
    #fines/payments to bank or pot = "bad" for the payer
    if kind == "go":
        fx = [(pid, "go")]
    elif kind in ("landgo", "parking"):
        fx = [(pid, "fanfare")]
    elif kind == "collect":
        fx = [(pid, "good")]
    elif kind in ("tax", "bank", "pot"):
        fx = [(pid, "bad")]
    elif kind in ("player", "everyone"):
        fx = [(k, "good") for k in deltas if k not in (pid, "pot")]
    else:
        fx = []
    for who, tone in fx:
        G["seq"] += 1
        G["events"].append({"seq": G["seq"], "who": who, "kind": tone})
    del G["events"][:-50]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/state":
            with lock:
                return self.send(200, json.dumps(public_state()))
        if self.path.split("?")[0] == "/":
            return self.send(200, PAGE, "text/html; charset=utf-8")
        self.send(404, "{}")

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            path = self.path.split("?")[0]
            with lock:
                if path == "/api/join":
                    pid = join(body.get("name", ""))
                    return self.send(
                        200, json.dumps({"id": pid, "state": public_state()})
                    )
                if path == "/api/action":
                    act(
                        body.get("id"),
                        body.get("type"),
                        body.get("amount"),
                        body.get("to"),
                    )
                    return self.send(200, json.dumps({"state": public_state()}))
                if path == "/api/reset":
                    if RESET_PASSWORD and not hmac.compare_digest(
                        str(body.get("password", "")).encode(), RESET_PASSWORD.encode()
                    ):
                        raise ValueError("Wrong password. The game was not reset.")
                    G["players"].clear()
                    G["history"].clear()
                    G["log"].clear()
                    G["pot"] = 0
                    return self.send(200, json.dumps({"state": public_state()}))
            self.send(404, "{}")
        except ValueError as e:
            self.send(400, json.dumps({"error": str(e)}))
        except Exception:
            self.send(500, json.dumps({"error": "Something went wrong."}))


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#cfe5d3">
<title>Monopoly Bank</title>
<style>
:root{
  --board:#cfe5d3; --ink:#1b2a20; --paper:#fbf6e6; --line:#1b2a20;
  --b500:#f0a35b; --b100:#f6d66b; --b50:#9cc3e6; --b20:#a9d6a0; --b5:#f0b7c4;
  --red:#d8352a; --muted:#51655a;
  --serif:Rockwell,"Roboto Slab","Rockwell Nova",Georgia,"Times New Roman",serif;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{font-size:18px}
body{margin:0}
body{background:var(--board);color:var(--ink);font-family:var(--sans);font-size:1rem;
  padding:max(14px,env(safe-area-inset-top)) 14px max(28px,env(safe-area-inset-bottom));
  max-width:520px;margin:0 auto;line-height:1.35}
h1,h2{font-family:var(--serif);margin:0}
h2{font-size:1.1rem;margin-bottom:8px}
.hidden{display:none!important}
.card{background:var(--paper);border:2px solid var(--line);border-radius:6px;padding:14px;margin-bottom:14px}

/* join */
.join{margin-top:12vh}
.join h1{font-size:2.3rem;line-height:1.05;margin-bottom:6px}
.join p{color:var(--muted);margin:0 0 18px}

/* inputs & buttons */
input,select{width:100%;font:inherit;padding:13px 12px;border:2px solid var(--line);border-radius:6px;background:#fff;color:var(--ink)}
input:focus,select:focus,button:focus-visible{outline:3px solid var(--red);outline-offset:1px}
button{font:inherit;font-weight:700;border:2px solid var(--line);border-radius:6px;padding:13px 12px;
  background:var(--b100);color:var(--ink);cursor:pointer;min-height:50px;touch-action:manipulation}
button:active{transform:translateY(2px)}
button.wide{width:100%}
button.ghost{background:transparent;font-weight:600;min-height:44px}
.row{display:flex;gap:8px;margin-top:8px}
.row>*{flex:1;min-width:0}
.row>button{flex:0 0 auto;min-width:96px}
.chips{display:flex;gap:8px;margin-top:8px}
.chips button{flex:1;min-width:0;min-height:40px;padding:8px 4px;background:#fff}

/* balance: styled like a banknote */
.note{background:var(--b100);border:2px solid var(--line);border-radius:6px;padding:6px;margin-bottom:14px}
.note-in{border:1.5px solid var(--line);border-radius:3px;padding:12px 14px;display:flex;
  justify-content:space-between;align-items:flex-end;gap:10px}
.who{font-family:var(--serif);font-weight:700;font-size:1.05rem;word-break:break-word}
.sub{font-size:.85rem;color:#4a4220}
.bal{font-family:var(--serif);font-weight:800;font-size:2.6rem;line-height:1;text-align:right}

/* quick actions */
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:14px}
.grid button{display:flex;flex-direction:column;align-items:flex-start;gap:2px;text-align:left;padding:12px;min-height:76px}
.grid .amt{font-family:var(--serif);font-size:1.25rem}
.grid .lbl{font-size:.95rem}
.go{background:var(--b500)} .land{background:var(--b100)} .tax{background:var(--b50)}
.park{background:var(--red);color:#fff}
.park .sm{font-weight:500;font-size:.8rem;opacity:.95}

/* players & log */
.players{list-style:none;margin:0;padding:0}
.players li{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-top:1px solid #cfc7a8}
.players li:first-child{border-top:0}
.players .me{font-weight:700}
.players .n{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.players .v{font-family:var(--serif);font-weight:700}
.pot{display:flex;justify-content:space-between;padding-top:10px;margin-top:6px;border-top:2px solid var(--line);font-weight:700}
.log{list-style:none;margin:0;padding:0;max-height:260px;overflow:auto}
.log li{padding:6px 0;border-top:1px solid #cfc7a8;font-size:.92rem}
.log li:first-child{border-top:0}
.log time{color:var(--muted);margin-right:8px;font-variant-numeric:tabular-nums}
.empty{color:var(--muted)}

#toast{position:fixed;left:14px;right:14px;bottom:max(16px,env(safe-area-inset-bottom));max-width:492px;margin:0 auto;
  background:var(--ink);color:#fff;padding:12px 14px;border-radius:6px;font-weight:600;
  opacity:0;pointer-events:none;transition:opacity .15s}
#toast.show{opacity:1}
#toast.err{background:var(--red)}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>

<section id="join" class="join hidden">
  <h1>Monopoly Bank</h1>
  <p>Enter your name to get your starting cash.</p>
  <input id="name" placeholder="Your name" maxlength="20" autocomplete="off" autocapitalize="words">
  <div class="row"><button class="wide" id="joinBtn" style="background:var(--b20)">Join game</button></div>
</section>

<main id="app" class="hidden">
  <div class="note"><div class="note-in">
    <div><div class="who" id="myName"></div><div class="sub">Your cash</div></div>
    <div class="bal" id="myBal"></div>
  </div></div>

  <div class="card">
    <h2>Pay a player</h2>
    <select id="toSel"></select>
    <div class="row"><input id="plAmt" type="number" inputmode="numeric" min="1" placeholder="Amount"><button id="plBtn">Pay player</button></div>
    <div class="row"><button class="wide" id="everyoneBtn" style="background:var(--b5)">Pay everyone (amount each)</button></div>
    <div class="sub" style="margin-top:6px;color:var(--muted)">Rent and deals.</div>
  </div>

  <div class="card">
    <h2>Bank</h2>
    <div class="row"><input id="bankAmt" type="number" inputmode="numeric" min="1" placeholder="Amount"></div>
    <div class="row">
      <button id="bankBtn">Pay bank</button>
      <button id="collectBtn" style="background:var(--b20)">Collect from bank</button>
    </div>
    <div class="sub" style="margin-top:6px;color:var(--muted)">Property, houses, mortgage fees, or bank payouts.</div>
  </div>

  <div class="card">
    <h2>Pay Free Parking</h2>
    <div class="row"><input id="potAmtInput" type="number" inputmode="numeric" min="1" placeholder="Amount"><button id="potBtn" style="background:var(--b5)">Pay pot</button></div>
    <div class="sub" style="margin-top:6px;color:var(--muted)">Chance cards and fines that go into the Free Parking pot.</div>
  </div>

  <div class="grid">
    <button class="land" data-act="landgo"><span class="amt" id="landAmt"></span><span class="lbl">Land on Go</span></button>
    <button class="go" data-act="go"><span class="amt" id="goAmt"></span><span class="lbl">Pass Go</span></button>
    <button class="park" data-act="parking"><span class="amt" id="potAmt"></span><span class="lbl">Land on Free Parking</span></button>
    <button class="tax" data-act="tax"><span class="amt" id="taxAmt"></span><span class="lbl">Pay income tax</span></button>
  </div>

  <div class="card">
    <h2>Players</h2>
    <ul class="players" id="players"></ul>
    <div class="pot"><span>Free Parking pot</span><span id="potList"></span></div>
  </div>

  <div class="card">
    <h2>Recent moves</h2>
    <ul class="log" id="log"></ul>
    <div class="row"><button class="ghost" id="undoBtn">Undo my last move</button></div>
  </div>

  <button class="ghost wide" id="resetBtn">Reset game for everyone</button>
</main>

<div id="toast"></div>

<script>
const $ = id => document.getElementById(id);
const money = n => (n < 0 ? "-$" : "$") + Math.abs(n).toLocaleString();
const signed = n => n < 0 ? "(-$" + Math.abs(n).toLocaleString() + ")" : "+$" + n.toLocaleString();

let audioCtx = null;
function chaching() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const t0 = audioCtx.currentTime;
    [[1318.5, 0], [1760, 0.09]].forEach(([freq, delay]) => {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = "triangle";
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.0001, t0 + delay);
      g.gain.exponentialRampToValueAtTime(0.4, t0 + delay + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + delay + 0.6);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(t0 + delay); o.stop(t0 + delay + 0.65);
    });
  } catch (e) {}
}

// phones keep audio locked until a tap, so wake it up on any touch
function unlockAudio() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
  } catch (e) {}
}
["pointerdown", "touchstart", "click", "keydown"].forEach(ev =>
  document.addEventListener(ev, unlockAudio, {passive: true}));

// low, falling "womp" for money going out to the bank or Free Parking
function buzz() {
  try {
    unlockAudio();
    const t0 = audioCtx.currentTime;
    [[330, 0], [220, 0.16]].forEach(([freq, delay]) => {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = "sawtooth";
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.0001, t0 + delay);
      g.gain.exponentialRampToValueAtTime(0.2, t0 + delay + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + delay + 0.4);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(t0 + delay); o.stop(t0 + delay + 0.45);
    });
  } catch (e) {}
}

// brassy trumpet fanfare for landing on Go or Free Parking
function fanfare() {
  try {
    unlockAudio();
    const t0 = audioCtx.currentTime;
    [[392, 0, 0.12], [392, 0.14, 0.12], [392, 0.28, 0.12], [523.25, 0.42, 0.34], [659.25, 0.78, 0.7]]
      .forEach(([freq, delay, dur]) => {
        [-6, 6].forEach(detune => {
          const o = audioCtx.createOscillator(), f = audioCtx.createBiquadFilter(), g = audioCtx.createGain();
          o.type = "sawtooth";
          o.frequency.value = freq;
          o.detune.value = detune;
          f.type = "lowpass";
          f.frequency.setValueAtTime(600, t0 + delay);
          f.frequency.exponentialRampToValueAtTime(3000, t0 + delay + 0.06);
          g.gain.setValueAtTime(0.0001, t0 + delay);
          g.gain.exponentialRampToValueAtTime(0.14, t0 + delay + 0.02);
          g.gain.setValueAtTime(0.14, t0 + delay + dur);
          g.gain.exponentialRampToValueAtTime(0.0001, t0 + delay + dur + 0.15);
          o.connect(f); f.connect(g); g.connect(audioCtx.destination);
          o.start(t0 + delay); o.stop(t0 + delay + dur + 0.2);
        });
      });
  } catch (e) {}
}

// quick rising sparkle for passing Go
function goTone() {
  try {
    unlockAudio();
    const t0 = audioCtx.currentTime;
    [523.25, 659.25, 783.99, 1046.5].forEach((freq, i) => {
      const d = i * 0.07;
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = "sine";
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.0001, t0 + d);
      g.gain.exponentialRampToValueAtTime(0.3, t0 + d + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.35);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(t0 + d); o.stop(t0 + d + 0.4);
    });
  } catch (e) {}
}

// play a sound only for events addressed to this player
let lastSeq = null;
function maybeChime() {
  if (!S || typeof S.seq !== "number") return;
  if (lastSeq === null) { lastSeq = S.seq; return; }
  const mine = (S.events || []).filter(e => e.seq > lastSeq && e.who === me);
  if (mine.some(e => e.kind === "good")) chaching();
  if (mine.some(e => e.kind === "bad")) buzz();
  if (mine.some(e => e.kind === "fanfare")) fanfare();
  if (mine.some(e => e.kind === "go")) goTone();
  lastSeq = Math.max(lastSeq, S.seq);
}

let me = null, S = null, selKey = "";
try { me = localStorage.getItem("mb_id"); } catch (e) {}

function toast(msg, err) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "show" + (err ? " err" : "");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.className = "", 2400);
}

async function api(path, body) {
  const r = await fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {})
  });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || "Request failed.");
  return j;
}

function render() {
  if (!S) return;
  const mine = S.players.find(p => p.id === me);
  if (!mine) {
    me = null;
    try { localStorage.removeItem("mb_id"); } catch (e) {}
    $("app").classList.add("hidden");
    $("join").classList.remove("hidden");
    return;
  }
  $("join").classList.add("hidden");
  $("app").classList.remove("hidden");

  $("myName").textContent = mine.name;
  $("myBal").textContent = money(mine.balance);
  $("goAmt").textContent = signed(S.go);
  $("landAmt").textContent = signed(S.landgo);
  $("taxAmt").textContent = signed(-Math.max(0, Math.min(Math.round(mine.balance * 0.1), S.taxcap)));
  $("potAmt").textContent = money(S.pot);
  $("potList").textContent = money(S.pot);

  const ul = $("players");
  ul.textContent = "";
  [...S.players]
    .sort((a, b) => b.balance - a.balance || a.name.localeCompare(b.name))
    .forEach((p, i) => {
    const li = document.createElement("li");
    const n = document.createElement("span");
    n.className = "n" + (p.id === me ? " me" : "");
    n.textContent = (i + 1) + ". " + p.name + (p.id === me ? " (you)" : "");
    const v = document.createElement("span");
    v.className = "v"; v.textContent = money(p.balance);
    li.append(n, v); ul.append(li);
  });

  // rebuild the recipient list only when the player list changes, so a picked name stays put
  const others = S.players.filter(p => p.id !== me);
  const key = others.map(p => p.id + p.name).join("|");
  if (key !== selKey) {
    const sel = $("toSel"), prev = sel.value;
    selKey = key; sel.textContent = "";
    if (!others.length) {
      sel.add(new Option("Waiting for other players", ""));
    } else {
      others.forEach(p => sel.add(new Option(p.name, p.id)));
      if (others.some(p => p.id === prev)) sel.value = prev;
    }
  }

  const log = $("log");
  log.textContent = "";
  if (!S.log.length) {
    const li = document.createElement("li"); li.className = "empty"; li.textContent = "No moves yet.";
    log.append(li);
  }
  S.log.forEach(e => {
    const li = document.createElement("li");
    const t = document.createElement("time"); t.textContent = e.t;
    li.append(t, document.createTextNode(e.msg)); log.append(li);
  });
}

async function act(type, extra, clear) {
  try {
    const j = await api("/api/action", Object.assign({id: me, type}, extra || {}));
    S = j.state; render();
    maybeChime();
    if (clear) clear.value = "";
    if (navigator.vibrate) navigator.vibrate(15);
  } catch (e) { toast(e.message, true); }
}

document.querySelectorAll("[data-act]").forEach(b => b.onclick = () => act(b.dataset.act));
$("bankBtn").onclick = () => act("bank", {amount: $("bankAmt").value}, $("bankAmt"));
$("collectBtn").onclick = () => act("collect", {amount: $("bankAmt").value}, $("bankAmt"));
$("plBtn").onclick = () => act("player", {amount: $("plAmt").value, to: $("toSel").value}, $("plAmt"));
$("potBtn").onclick = () => act("pot", {amount: $("potAmtInput").value}, $("potAmtInput"));
$("undoBtn").onclick = () => act("undo");
$("everyoneBtn").onclick = () => act("everyone", {amount: $("plAmt").value}, $("plAmt"));
// quick-entry buttons under every amount box
document.querySelectorAll('input[type="number"]').forEach(inp => {
  const wrap = document.createElement("div");
  wrap.className = "chips";
  [1, 5, 20, 50, 100].forEach(v => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = "+" + v;
    b.onclick = () => {
      inp.value = (parseInt(inp.value, 10) || 0) + v;
    };
    wrap.append(b);
  });

  inp.parentElement.after(wrap);
});
$("resetBtn").onclick = async () => {
  let pw = "";
  if (S && S.reset_locked) {
    pw = prompt("Enter the reset password:");
    if (pw === null) return;
  } else if (!confirm("Reset the game? This removes all players and money for everyone.")) return;
  try { S = (await api("/api/reset", {password: pw})).state; render(); toast("Game reset."); } catch (e) { toast(e.message, true); }
};

async function doJoin() {
  try {
    const j = await api("/api/join", {name: $("name").value});
    me = j.id; S = j.state;
    try { localStorage.setItem("mb_id", me); } catch (e) {}
    render();
  } catch (e) { toast(e.message, true); }
}
$("joinBtn").onclick = doJoin;
$("name").addEventListener("keydown", e => { if (e.key === "Enter") doJoin(); });

async function poll() {
  try { S = await (await fetch("/api/state", {cache: "no-store"})).json(); render(); maybeChime(); } catch (e) {}
}
poll().then(() => { if (!me) $("join").classList.remove("hidden"); });
setInterval(poll, 1500);
</script>
</body>
</html>
"""


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument(
        "--reset-password",
        default=os.environ.get("MONOPOLY_RESET_PASSWORD", ""),
        help="require this password to reset the game for everyone",
    )
    args = ap.parse_args()
    port = args.port
    RESET_PASSWORD = args.reset_password
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("\nMonopoly Bank is running.")
    print(f"  Everyone on your Wi-Fi opens:  http://{lan_ip()}:{port}")
    print(f"  On this computer:              http://localhost:{port}")
    print("in a separate terminal:")
    print(f"cloudflared tunnel --url http://localhost:{port}")
    if RESET_PASSWORD:
        print("  Reset is password-protected.")
    print("  Press Ctrl+C to stop.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
