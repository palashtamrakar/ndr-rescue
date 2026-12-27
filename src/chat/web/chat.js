"use strict";
// The customer's chat. Text from the server is only ever added as text, never as HTML.

const home = "/api/chat/" + encodeURIComponent(location.pathname.split("/")[2]);
const url = home + "/messages";
const LANG = { hinglish: "hi-Latn", tanglish: "ta-Latn" };
const $ = (id) => document.getElementById(id);
const log = $("log"), box = $("box"), scroller = $("scroll");
const pending = new Map(); // client_id -> list item, until the server has the message
let last = 0, rest = 0, waiting = 0, polling = false, again = false, missed = 0, lastTap = 0;
let form = {}; // what stands in the boxes for the address
let words = { failed: "Not sent. Tap to try again.", offline: "No connection. We keep trying." };
let lastRun = "";
let asked = null; // the choices of the newest message from us, and where they are drawn

function el(tag, name, text) {
  const node = document.createElement(tag);
  if (name) node.className = name;
  if (text) node.textContent = text;
  return node;
}

// A request that gets no answer must end by itself, or the page stands still for ever.
const ask = (address, options, seconds) => fetch(address, { ...options, signal: AbortSignal.timeout && AbortSignal.timeout(seconds * 1000) });

// What was not sent yet, and what is still in the box, survive a refresh of this tab.
const store = "unsent:" + location.pathname;
function keep() {
  const unsent = [...pending].map(([id, item]) => ({ id, text: item.said, seen: item.seen }));
  try {
    sessionStorage.setItem(store, JSON.stringify({ unsent, draft: box.value, form }));
  } catch { /* storage is off: the page works without it */ }
}

function bring() {
  let kept = {};
  try {
    kept = JSON.parse(sessionStorage.getItem(store)) || {};
  } catch { /* nothing kept */ }
  if (!box.value && kept.draft) box.value = kept.draft;
  grow();
  for (const input of log.querySelectorAll(".address input")) input.value = form[input.name] = (kept.form || {})[input.name] || "";
  for (const { id, text, seen } of kept.unsent || []) {
    const item = draw(id, text, seen);
    failed(id, text, item);
  }
}

// "https://shop.example@evil.example" leads to the second name, so an address with a name in front is no link
function safe(address) {
  try {
    const found = new URL(address);
    return found.protocol === "https:" && !found.username && !found.password;
  } catch {
    return false;
  }
}

// Web addresses in our own messages (the payment link) become links. Everything stays plain text.
// The one in a message of the bot is where to pay, so it looks like it, with the name of the site under it.
function fill(node, text, links, pay) {
  for (const part of links ? text.split(/(https:\/\/[^\s]+)/) : [text]) {
    if (links && part.startsWith("https://") && safe(part)) {
      const a = el("a", pay ? "pay" : "", pay ? words.opt_pay_online : part);
      if (pay) a.append(el("small", "", new URL(part).hostname));
      a.href = part;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      node.append(a);
    } else node.append(part);
  }
}

// The script tells which language a part is in. That helps screen readers when a message is in two languages.
function speaks(text, language) {
  if (/[\u0900-\u097f]/.test(text)) return "hi";
  if (/[\u0b80-\u0bff]/.test(text)) return "ta";
  return ["hinglish", "tanglish"].includes(language) ? LANG[language] : "en";
}

function bubble(who, text, language, at) {
  const own = who === "customer", item = el("li", own ? "msg own" : "msg"), meta = el("div", "meta");
  if (who === "bot") meta.append(el("span", "", "Dellivery"));
  if (who === "team") meta.append(el("span", "person", words.team));
  if (at) {
    const time = el("time", "", new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
    time.dateTime = at;
    meta.append(time);
  }
  if (!own) item.append(meta);
  for (const part of who === "bot" ? text.split("\n\n") : [text]) { // two languages: one part each
    const say = el("div", "body");
    if (!own) say.lang = speaks(part, language);
    fill(say, part, !own, who === "bot");
    item.append(say);
  }
  if (own) item.append(meta); // only a time, so it goes under the words
  return item;
}

function show(m, ask) {
  if (m.seq <= last) return;
  last = m.seq;
  const sent = m.client_id && pending.get(m.client_id), own = m.from === "customer";
  const item = bubble(m.from, own ? meant(m.text) : m.text, m.language, m.at);
  const run = m.from + m.at.slice(0, 16); // the same sender within the same minute
  if (run === lastRun) item.classList.add("on");
  lastRun = run;
  if (sent) {
    pending.delete(m.client_id);
    sent.remove();
    keep();
  }
  log.insertBefore(item, log.querySelector(".pending"));
  if (own) answered();
  else offer(item, m.options || [], ask && ask.seq === m.seq ? ask : {});
}

// ---- Ways to answer. They belong to the newest message from us, and go once it is answered: the answer itself says what
// was picked. Everything here only sends a text that a customer could type.
function lines(node, label) { // a label in two languages gets a line for each
  for (const part of label.split(" / ")) {
    const line = el("span", "", part);
    line.lang = speaks(part, document.documentElement.lang);
    node.append(line);
  }
  return node;
}

function press(node, text) {
  node.type = "button";
  const drawnAt = Date.now();
  node.addEventListener("click", () => tapped(drawnAt) && send(text));
  return node;
}

// The second of two quick taps lands on a question that nobody has read yet
function tapped(drawnAt) {
  if (Date.now() - drawnAt < 1000 || Date.now() - lastTap < 1500) return false;
  lastTap = Date.now();
  return true;
}

function offer(item, options, way) {
  answered();
  asked = null;
  form = {};
  if (!options.length && !way.kind) return;
  const place = el("div", "ways fresh"), yesNo = options.length > 0 && !/^[1-9]$/.test(options[0].send);
  setTimeout(() => place.classList.remove("fresh"), 1000);
  const table = [];
  if (way.kind === "times") table.push(times(way));
  if (way.kind === "times" && way.note) table.push(el("p", "", way.note));
  if (way.kind === "address") place.append(address(way));
  options.forEach((o, n) => {
    if (way.kind === "times" && way.instead.includes(o.send)) {
      place.append(...table.splice(0)); // the table stands where the first of its times stood
      return;
    }
    const label = (yesNo && [way.yes, way.no][n]) || o.label; // the first of two answers is the yes that books it
    place.append(press(lines(el("button", yesNo && n < 2 ? ["primary", "quiet"][n] : ""), label), o.send));
  });
  place.append(...table);
  if (way.more && way.more.length) place.append(...more(way.more));
  item.classList.add("asks");
  item.append(place);
  asked = { options, place };
}

function times({ slots, rows, passed }) {
  const table = el("table", "times"), head = el("tr");
  head.append(el("td"));
  for (const { day, date } of rows) {
    const cell = el("th", "", day);
    cell.scope = "col";
    cell.append(el("small", "", date));
    head.append(cell);
  }
  table.append(head, ...slots.map((slot, n) => {
    const row = el("tr"), name = el("th", "", slot);
    name.scope = "row";
    row.append(name, ...rows.map((day) => {
      const cell = el("td");
      if (!day.times[n]) cell.append(el("div", "past", passed));
      else {
        const box = press(el("button"), day.times[n]);
        box.setAttribute("aria-label", day.times[n]);
        cell.append(box);
      }
      return cell;
    }));
    return row;
  }));
  return table;
}

// The parts are sent as one line in the form that the bot reads without a mistake: "14 MG Road, near Water tank, 411001"
function address({ parts, button }) {
  const boxes = el("form", "address"), go = el("button", "primary", button), drawnAt = Date.now();
  boxes.noValidate = true;
  for (const { part, label } of parts) {
    const name = el("label", "", label), input = el("input");
    Object.assign(input, { name: part, type: "text", maxLength: part === "pincode" ? 7 : 150 });
    input.autocomplete = { line1: "street-address", pincode: "postal-code" }[part] || "off";
    if (part === "pincode") input.inputMode = "numeric";
    input.addEventListener("input", () => {
      form[part] = input.value;
      input.removeAttribute("aria-invalid");
      keep();
    });
    name.append(input);
    boxes.append(name);
  }
  boxes.append(go);
  boxes.addEventListener("submit", (event) => {
    event.preventDefault();
    const said = {};
    for (const { part } of parts) said[part] = boxes.elements[part].value.trim().replace(/[\s,]+$/, "");
    if (said.pincode) said.pincode = said.pincode.replace(/\s/g, "");
    if (said.landmark) said.landmark = "near " + said.landmark.replace(/^near\s+/i, "");
    // The landmark may stay empty beside other boxes: the bot asks for it, and says why it is needed
    const empty = parts.find(({ part }) => part === "pincode" ? !/^\d{6}$/.test(said.pincode) : !said[part] && (part !== "landmark" || parts.length === 1));
    if (empty) {
      boxes.elements[empty.part].setAttribute("aria-invalid", "true");
      boxes.elements[empty.part].focus();
    } else if (tapped(drawnAt)) {
      form = {};
      send(["line1", "landmark", "pincode"].map((part) => said[part]).filter(Boolean).join(", "));
    }
  });
  return boxes;
}

function more(wishes) { // "Something else", closed at first
  const open = el("button", "quiet", words.else), list = el("div", "more");
  open.type = "button";
  open.setAttribute("aria-expanded", "false");
  list.hidden = true;
  open.addEventListener("click", () => {
    list.hidden = !list.hidden;
    open.setAttribute("aria-expanded", String(!list.hidden));
    if (!list.hidden) list.scrollIntoView({ block: "nearest" });
  });
  list.append(...wishes.map((w) => press(el("button", "", w.label), w.send)));
  return [open, list];
}

// A bare "2" says little a minute later, so the page shows the words that stood on the button.
function meant(text) {
  const picked = asked && asked.options.find((o) => o.send === text.trim());
  return picked ? picked.label.split(" / ")[0] : text;
}

function answered() {
  if (!asked || asked.done) return;
  asked.done = true;
  if (asked.place.contains(document.activeElement)) scroller.focus({ preventScroll: true }); // Tab goes on from here
  asked.place.closest(".msg").classList.remove("asks");
  asked.place.remove();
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
    const answer = await ask(url + "?after=" + last, { cache: "no-store" }, 10);
    missed = answer.ok ? 0 : missed + 1;
    if (answer.ok) {
      const data = await answer.json(), before = last;
      dress(data);
      data.messages.forEach((m) => show(m, data.ask));
      if (last !== before && near) down();
    }
  } catch {
    missed += 1; // the next round tries again
  }
  $("offline").textContent = words.offline;
  $("offline").hidden = missed < 2;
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
  box.placeholder = words.type;
  box.setAttribute("aria-label", words.type);
  $("send").textContent = words.send;
  $("safety").textContent = words.safety;
  $("closed").textContent = words.closed;
  $("persona").hidden = !data.reviewer;
  $("closed").hidden = !data.closed;
  $("form").hidden = data.closed;
  slip(data.parcel);
  tongues(data);
  $("help").hidden = !data.help;
  if (data.help) $("help").textContent = data.help.label;
  help = data.help;
  servers = data.call && data.call.servers;
  $("call-label").textContent = words.call;
  $("call-end").textContent = words.call_end;
  $("call").hidden = !servers || Boolean(call) || !AudioCall.possible();
}

let help = null, drawn = "", was = "";
$("help").addEventListener("click", () => help && tapped(0) && send(help.send));

function slip(parcel) {
  const now = JSON.stringify(parcel);
  if (now === drawn) return; // so a screen reader is told once
  drawn = now;
  const [label, last4] = $("slip-number").children, state = parcel.state || {}, band = $("slip-state");
  $("slip").classList.remove("empty");
  $("slip-goods").textContent = parcel.goods;
  const cut = (parcel.due || "").indexOf(", "), [cash, how] = $("slip-due").children; // "₹649, cash on delivery"
  $("slip-due").hidden = !parcel.due;
  cash.textContent = cut < 0 ? parcel.due || "" : parcel.due.slice(0, cut);
  how.textContent = cut < 0 ? "" : parcel.due.slice(cut + 2);
  label.textContent = parcel.number;
  last4.textContent = parcel.last4;
  band.hidden = !parcel.state;
  band.className = "parcel-state " + (state.colour || "") + (was && was !== "green" && state.colour === "green" ? " now" : "");
  was = state.colour || "none";
  band.children[0].textContent = state.headline || "";
  band.children[1].textContent = state.text || "";
  $("slip-steps").hidden = !state.steps;
  $("slip-steps").replaceChildren(...(state.steps || []).map((step) => {
    const row = el("li", step.kind);
    row.append(el("strong", "", step.name), step.text);
    return row;
  }));
}

// ---- The language. It is chosen on the page and never sent as a message
function tongues({ language, languages }) {
  const list = $("language");
  list.hidden = languages.length < 2;
  list.setAttribute("aria-label", words.language);
  if (list.children.length !== languages.length) {
    list.replaceChildren(...languages.map(({ code, name }) => Object.assign(el("option", "", name), { value: code, lang: LANG[code] || code })));
  }
  if (!list.disabled && document.activeElement !== list) list.value = language;
}

$("language").addEventListener("change", async () => {
  const list = $("language");
  list.disabled = true;
  try {
    await ask(home + "/language", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language: list.value }),
    }, 20);
  } catch { /* the next answer of the server shows which language it is */ }
  list.disabled = false;
  await poll();
});

function newId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

function draw(id, text, seen) {
  const item = bubble("customer", meant(text));
  item.classList.add("pending");
  Object.assign(item, { said: text, seen });
  pending.set(id, item);
  log.append(item);
  return item;
}

function send(text) {
  const id = newId(), item = draw(id, text, last); // `last`: the question the customer sees while answering
  answered();
  keep();
  deliver(id, text, item);
}

function failed(id, text, item) {
  const retry = el("button", "retry", words.failed); // the same id, so it can never be handled twice
  retry.type = "button";
  retry.addEventListener("click", () => {
    retry.remove();
    deliver(id, text, item);
  });
  item.append(retry);
}

async function deliver(id, text, item) {
  waiting += 1;
  $("typing").hidden = false;
  down();
  let ok = false;
  try {
    const answer = await ask(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, client_id: id, seen: item.seen }),
    }, 40); // the server itself gives up after 25
    ok = answer.ok;
  } catch { /* handled below */ }
  waiting -= 1;
  $("typing").hidden = waiting === 0;
  await poll();
  if (!ok && pending.has(id)) failed(id, text, item);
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
box.addEventListener("input", () => {
  grow();
  keep();
});
let tall = 0;
new ResizeObserver(() => { // the keyboard opens or closes: the newest question stays in view
  const wasNear = scroller.scrollTop > rest - 120;
  if (scroller.clientHeight !== tall && wasNear) down();
  tall = scroller.clientHeight;
}).observe(scroller);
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

function bar(text, colour) { // blue while it rings, green while they talk, none when it is over
  const open = Boolean(colour);
  clearTimeout(barTimer);
  $("callbar").className = "note " + colour;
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
  bar(text, "");
  poll();
}

async function ring() {
  const mine = call = {};
  mine.audio = new AudioCall(servers, {
    connected: () => {
      if (mine.clock) return; // it can drop for a moment and come back
      const from = Date.now();
      bar(words.call_on, "green");
      mine.clock = setInterval(() => {
        const s = Math.floor((Date.now() - from) / 1000);
        $("call-time").textContent = Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
      }, 1000);
    },
    failed: () => call === mine && finish(words.call_failed, "failed"),
  });
  $("call").hidden = true;
  bar(words.call_wait, "blue");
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
document.addEventListener("click", (event) => { if (!event.target.closest("#persona")) $("persona").open = false; });
$("call-end").addEventListener("click", () => call && finish(words.call_over, "customer"));
window.addEventListener("pagehide", () => call && finish(words.call_over, "customer"));

poll().then(() => {
  bring();
  down();
});
setInterval(poll, 2000);
