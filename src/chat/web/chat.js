"use strict";
// The customer's chat. Text from the server is only ever added as text, never as HTML.

const home = "/api/chat/" + encodeURIComponent(location.pathname.split("/")[2]);
const url = home + "/messages";
const LANG = { hinglish: "hi-Latn", tanglish: "ta-Latn" };
const $ = (id) => document.getElementById(id);
const log = $("log"), box = $("box"), choices = $("choices"), scroller = $("scroll");
const pending = new Map(); // client_id -> list item, until the server has the message
let last = 0, rest = 0, waiting = 0, polling = false, again = false, words = { failed: "Not sent. Tap to try again." };

function el(tag, name, text) {
  const node = document.createElement(tag);
  if (name) node.className = name;
  if (text) node.textContent = text;
  return node;
}

// Web addresses in our own messages (the payment link) become links. Everything stays plain text.
function fill(node, text, links) {
  for (const part of links ? text.split(/(https:\/\/[^\s]+)/) : [text]) {
    if (links && part.startsWith("https://")) {
      const a = el("a", "", part);
      a.href = part;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      node.append(a);
    } else node.append(part);
  }
}

function bubble(who, text, language) {
  const item = el("li", who), say = el("div", "say");
  if (language) say.lang = LANG[language] || language;
  fill(say, text, who !== "customer");
  item.append(say);
  return item;
}

function show(m) {
  if (m.seq <= last) return;
  last = m.seq;
  const sent = m.client_id && pending.get(m.client_id);
  const item = bubble(m.from, m.text, m.language);
  const at = el("time", "", new Date(m.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
  at.dateTime = m.at;
  item.append(at);
  if (sent) {
    pending.delete(m.client_id);
    sent.remove();
  }
  const firstPending = log.querySelector(".pending");
  log.insertBefore(item, firstPending);
  offer(m.from === "customer" ? null : m.options);
}

// Buttons belong to the newest message only. A tap sends the same text a customer could type.
function offer(options) {
  choices.replaceChildren(...(options || []).map((o) => {
    const button = el("button", "", o.label);
    button.type = "button";
    button.addEventListener("click", () => send(o.send));
    return button;
  }));
}

// Goes to the end, or to the start of the newest message if that is too tall for the screen.
function down() {
  const newest = log.lastElementChild, end = scroller.scrollHeight - scroller.clientHeight;
  scroller.scrollTop = newest ? Math.min(end, newest.offsetTop - scroller.offsetTop - 14) : end;
  rest = scroller.scrollTop;
}

async function poll() {
  if (polling) {
    again = true;
    return;
  }
  polling = true;
  const near = scroller.scrollTop > rest - 120; // not reading older messages
  try {
    const answer = await fetch(url + "?after=" + last, { cache: "no-store" });
    if (answer.ok) {
      const data = await answer.json(), before = last;
      dress(data);
      data.messages.forEach(show);
      if (last !== before && near) down();
    }
  } catch { /* no network: the next round tries again */ }
  polling = false;
  if (again) {
    again = false;
    poll();
  }
}

function dress(data) {
  words = data.text;
  document.documentElement.lang = LANG[data.language] || data.language;
  document.title = $("title").textContent = words.title;
  $("brand").textContent = data.brand ? data.brand + " · Dellivery" : "Dellivery";
  box.placeholder = words.type;
  box.setAttribute("aria-label", words.type);
  $("send").setAttribute("aria-label", words.send);
  servers = data.call && data.call.servers;
  $("call-label").textContent = words.call;
  $("call-end").textContent = words.call_end;
  $("call").hidden = !servers || Boolean(call) || !AudioCall.possible();
}

function newId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

function send(text) {
  const id = newId(), item = bubble("customer pending", text);
  pending.set(id, item);
  log.append(item);
  offer(null);
  deliver(id, text, item);
}

async function deliver(id, text, item) {
  waiting += 1;
  $("typing").hidden = false;
  down();
  let ok = false;
  try {
    const answer = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, client_id: id }),
    });
    ok = answer.ok;
  } catch { /* handled below */ }
  waiting -= 1;
  $("typing").hidden = waiting === 0;
  await poll();
  if (!ok && pending.has(id)) {
    const retry = el("button", "retry", words.failed); // the same id, so it can never be handled twice
    retry.type = "button";
    retry.addEventListener("click", () => {
      retry.remove();
      deliver(id, text, item);
    });
    item.append(retry);
  }
  down();
}

function grow() {
  box.style.height = "auto";
  box.style.height = box.scrollHeight + 2 + "px";
  $("send").disabled = !box.value.trim();
}

$("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = box.value.trim();
  if (!text) return;
  box.value = "";
  grow();
  send(text);
});
box.addEventListener("input", grow);
box.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("form").requestSubmit();
  }
});

// ---- Audio calls. The customer rings, and somebody at the desk picks up in the console.
let servers = null, call = null, barTimer;

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

function tell(path, body, last) {
  return fetch(home + "/call" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
    keepalive: Boolean(last), // still sent if the page is being closed
  });
}

function bar(text, open) {
  clearTimeout(barTimer);
  $("callbar").hidden = false;
  $("call-text").textContent = text;
  $("call-time").textContent = "";
  $("call-end").hidden = !open;
  if (!open) barTimer = setTimeout(() => { $("callbar").hidden = true; }, 8000);
}

function finish(text, why) {
  const old = call;
  call = null;
  old.audio.close();
  clearInterval(old.clock);
  if (why && old.id) tell("/" + old.id + "/end", { failed: why === "failed" }, true).catch(() => {});
  bar(text, false);
  poll();
}

async function ring() {
  const mine = call = {};
  mine.audio = new AudioCall(servers, {
    connected: () => {
      if (mine.clock) return; // it can drop for a moment and come back
      const from = Date.now();
      bar(words.call_on, true);
      mine.clock = setInterval(() => {
        const s = Math.floor((Date.now() - from) / 1000);
        $("call-time").textContent = Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
      }, 1000);
    },
    failed: () => call === mine && finish(words.call_failed, "failed"),
  });
  $("call").hidden = true;
  bar(words.call_wait, true);
  try {
    const sdp = await mine.audio.offer();
    if (call !== mine) return;
    const answer = await tell("", { sdp });
    if (!answer.ok) throw new Error("refused");
    mine.id = (await answer.json()).id;
    if (call !== mine) await tell("/" + mine.id + "/end", {}); // hung up a moment ago
    while (call === mine) {
      await follow(mine);
      await wait(mine.answered ? 3000 : 1000);
    }
  } catch (error) {
    if (call === mine) finish(error.microphone ? words.call_mic : words.call_failed, "failed");
  }
}

async function follow(mine) {
  let now;
  try {
    const answer = await tell("/" + mine.id + "/beat");
    if (!answer.ok) return;
    now = await answer.json();
  } catch {
    return; // no network: the next round tries again
  }
  if (call !== mine) return;
  if (now.state === "ended") finish(now.missed ? words.call_missed : words.call_over);
  else if (now.state === "live" && !mine.answered) {
    mine.answered = true;
    await mine.audio.accept(now.answer);
  }
}

$("call").addEventListener("click", ring);
$("call-end").addEventListener("click", () => call && finish(words.call_over, "customer"));
window.addEventListener("pagehide", () => call && finish(words.call_over, "customer"));

poll().then(down);
setInterval(poll, 2000);
