'use strict';
// Everything from the server is put on the page as text (textContent and text nodes), never as HTML.

const $ = (id) => document.getElementById(id);

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

const chip = (text, colour) => el('span', { class: `chip ${colour || ''}` }, text);
const date = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const when = (iso) => (iso ? date.format(new Date(iso)) : '');

function age(iso, now) {
  const minutes = Math.max(0, Math.floor((new Date(now) - new Date(iso)) / 60000));
  if (minutes < 60) return `${minutes} m`;
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h`;
  return `${Math.floor(minutes / 1440)} d`;
}

// A case at the desk: minutes and hours while the desk is open, so never days.
const waited = (minutes) => (minutes < 60 ? `${minutes} m` : `${Math.floor(minutes / 60)} h`);

// The saved codes in plain words. The operator never has to know a code.
const ACT = {
  confirm: 'said yes', deny: 'said no', request_slot: 'wants a delivery time', fix_address: 'wants to change the address',
  pay_online: 'wants to pay online', refuse_delivery: 'does not want the parcel', opt_out: 'wants us to stop',
  abuse: 'is abusive', ask_concession: 'wants money off or a promise', ask_human: 'wants a person',
  delivery_question: 'asks about the delivery', off_topic: 'talks about something else', unsure: 'not sure',
};
const DAY = {
  TODAY: 'today', TOMORROW: 'tomorrow', DAY_AFTER: 'the day after tomorrow', PLUS_3: 'in 3 days', MON: 'Monday',
  TUE: 'Tuesday', WED: 'Wednesday', THU: 'Thursday', FRI: 'Friday', SAT: 'Saturday', SUN: 'Sunday',
  PAST: 'a day that has passed', UNCLEAR: 'day not clear', LATER_THAN_WINDOW: 'later than we can book',
};
const HAPPENED = { // what a case ended with, for Close and Hand back
  helped: 'We did what they wanted', could_not: 'We could not do what they wanted', no_answer: 'The customer did not answer',
  not_stop: 'It was not a STOP', not_needed: 'The bot could have done this',
};
const TOUCH = matchMedia('(pointer: coarse)').matches; // no keyboard, so no word about shortcuts
const rupees = (amount) => `₹${Number(amount).toLocaleString('en-IN')}`;

const S = {
  view: 'chats', page: 1, filters: {}, options: null, me: null,
  selected: null, chat: null, tab: 'card', drafts: new Map(), drawn: {},
  popup: null, // the chat whose STOP pop-up is showing
  deadline: 0,
  alerts: null, ending: null, // the cases I have heard a sound for, and the button that asks what happened
  call: null, ringing: [], // the audio call I am on, and the ones waiting for somebody
};

const READ_MS = 12000, SEND_MS = 60000; // a booking may wait for the courier system

async function api(path, body) {
  const request = { cache: 'no-store', credentials: 'same-origin' };
  if (AbortSignal.timeout) request.signal = AbortSignal.timeout(body === undefined ? READ_MS : SEND_MS);
  if (body !== undefined) {
    Object.assign(request, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  }
  let response, data;
  try {
    response = await fetch(`/ops/api${path}`, request);
    data = await response.json().catch((error) => { if (error.name !== 'SyntaxError') throw error; return {}; });
  } catch {
    throw new Error(body === undefined ? 'No connection to the server. It is tried again by itself.'
      : 'No answer from the server. Look at the chat before you try again: it may have worked.');
  }
  if (response.status === 401) {
    keep();
    location.replace('/ops?again=1'); // the login page says why
  }
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : 'That did not work. Try again.');
    error.status = response.status;
    throw error;
  }
  return data;
}

/* ---------- the place in the console ---------- */

// The address holds the page, the chat, the tab and the filters, so a refresh and the back button work. The search
// text is left out, because it can be a name. Half written answers are kept in this browser tab only.
function placeNow() {
  const place = new URLSearchParams();
  if (S.view !== 'chats') place.set('view', S.view);
  if (S.selected) place.set('chat', S.selected);
  if (S.tab !== 'card') place.set('tab', S.tab);
  if (S.page > 1) place.set('page', S.page);
  for (const [name, value] of Object.entries(S.filters)) if (value && name !== 'find') place.set(name, value);
  return `#${place}`;
}

function setPlace(step) { // `step`: the back button comes back to where we were
  const now = placeNow();
  if (S.going || now === (location.hash || '#')) return;
  history[step ? 'pushState' : 'replaceState'](null, '', `/ops${now}`);
}

function goTo(hash) {
  const place = new URLSearchParams(hash.slice(1));
  S.going = true;
  const known = [...$('filters').querySelectorAll('select')].map((s) => s.name);
  S.filters = { find: S.filters.find || '', ...Object.fromEntries([...place].filter(([name]) => known.includes(name))) };
  for (const select of $('filters').querySelectorAll('select')) {
    select.value = S.filters[select.name] || '';
    select.classList.toggle('on', Boolean(S.filters[select.name]));
  }
  S.page = Math.max(1, Number.parseInt(place.get('page'), 10) || 1);
  openTab(['card', 'book', 'timeline'].includes(place.get('tab')) ? place.get('tab') : 'card');
  const chat = place.get('chat');
  if (/^[0-9a-f-]{36}$/.test(chat || '')) select(chat);
  else pane('list');
  const view = place.get('view');
  show(view in PAGES ? view : 'chats');
  S.going = false;
  setPlace();
  refreshList();
}

function keep() {
  if (S.leaving) return;
  if (S.selected) S.drafts.set(S.selected, $('reply').value);
  const drafts = [...S.drafts].filter(([, text]) => text.trim());
  try {
    sessionStorage.setItem('desk', JSON.stringify({ name: S.me?.name || S.kept, place: placeNow(), drafts }));
  } catch { /* private mode: nothing is kept */ }
}

function comeBack() {
  let kept = {};
  try { kept = JSON.parse(sessionStorage.getItem('desk')) || {}; } catch { /* nothing kept */ }
  S.drafts = new Map(kept.drafts || []);
  S.kept = kept.name;
  goTo(location.hash || kept.place || '#');
}

let toastTimer;
function toast(text, bad) {
  const box = $('toast');
  box.textContent = text;
  box.className = `toast ${bad ? 'bad' : ''}`;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 6000);
}

// One request at a time, then wait. Calling it again while it runs makes it run once more straight after.
function poller(work, every) {
  let timer, running = false, again = false;
  async function run() {
    if (running) { again = true; return; }
    running = true;
    clearTimeout(timer);
    try {
      await work();
      $('offline').hidden = true;
    } catch (error) {
      if (!error.status || error.status >= 500) $('offline').hidden = false;
    }
    running = false;
    if (again) { again = false; run(); } else timer = setTimeout(run, every);
  }
  return run;
}

// Redraw a part of the page only when what it shows has changed, so typing and scrolling are left alone.
function changed(name, value) {
  const key = JSON.stringify(value);
  if (S.drawn[name] === key) return false;
  S.drawn[name] = key;
  return true;
}

function words(filter, code) {
  const found = (S.options?.[filter] || []).find(([value]) => value === code);
  return found ? found[1] : code;
}

/* ---------- the live list ---------- */

const FILTER_NAMES = {
  state: 'Any state', desk_reason: 'Any desk reason', failure_reason: 'Any failure reason',
  who: 'Free or taken', brand: 'Any brand', language: 'Any language', mode: 'Live and test',
};

function drawFilters(options) {
  if (!changed('options', options)) return;
  for (const select of $('filters').querySelectorAll('select')) {
    const name = select.name;
    select.replaceChildren(
      el('option', { value: '' }, FILTER_NAMES[name]),
      ...options[name].map(([value, label]) => el('option', { value }, label)),
    );
    select.value = S.filters[name] || '';
  }
}

async function loadList() {
  const query = new URLSearchParams({ ...S.filters, page: S.page });
  const data = await api(`/conversations?${query}`);
  if (query.toString() !== new URLSearchParams({ ...S.filters, page: S.page }).toString()) return;
  S.options = data.options;
  S.me = data.me;
  if (S.kept && S.kept !== S.me.name) { // somebody else logged in on this computer
    S.drafts.clear();
    $('reply').value = '';
  }
  S.kept = null;
  S.page = data.page;
  drawFilters(data.options);
  drawHeader(data);
  drawTrouble(data.trouble);
  drawList(data);
  drawOverdue(data);
  S.ringing = data.calls;
  drawCalls();
  const stops = data.my_stops; // my own chat with a STOP waiting comes to the front, wherever I am
  if (stops.length && (S.view !== 'chats' || !stops.includes(S.selected))) {
    select(stops.includes(S.selected) ? S.selected : stops[0]);
  }
}

function drawHeader(data) {
  $('who').textContent = `${data.me.name}, ${data.me.role}`;
  const manager = data.me.role === 'manager';
  document.querySelector('.manager-only').hidden = !manager;
  $('nav-people').hidden = !data.me.admin;
  const unseen = data.unseen_overrides;
  $('unseen').textContent = unseen;
  $('unseen').hidden = !unseen;
  $('override-alert').hidden = !unseen;
  $('override-alert').textContent =
    `${unseen} STOP ${unseen === 1 ? 'override' : 'overrides'} not yet seen. Open the report.`;
}

// Cases that must be noticed at once: a possible STOP, a serious report, or one that waits too long.
function drawOverdue(data) {
  $('overdue').hidden = !data.overdue;
  $('overdue').textContent = `${data.overdue} overdue`;
  S.title = data.overdue ? `(${data.overdue}) ${TITLE}` : TITLE;
  if (S.alerts && data.alerts.some((id) => !S.alerts.has(id))) tones([[520, 0], [390, 0.25]]); // one sound for each new one
  S.alerts = new Set(data.alerts);
}

// What is wrong with the app itself. A line about one chat opens it.
function drawTrouble(lines) {
  if (!changed('trouble', lines)) return;
  $('trouble').hidden = !lines.length;
  $('trouble').replaceChildren(...lines.map((line) => el('p', {}, line.chat
    ? el('button', { type: 'button', class: 'link', onclick: () => select(line.chat) }, line.text)
    : line.text)));
}

function drawList(data) {
  $('list-count').textContent = `${data.total} ${data.total === 1 ? 'chat' : 'chats'}`;
  $('page-of').textContent = `Page ${data.page} of ${data.pages}`;
  $('pager').hidden = data.pages < 2;
  $('prev').disabled = data.page <= 1;
  $('next').disabled = data.page >= data.pages;
  const used = Object.entries(S.filters).filter(([name, value]) => value && name !== 'find').length;
  $('filters-open').textContent = used ? `Filters: ${used}` : 'Filters';
  $('filters-open').classList.toggle('on', used > 0);
  $('clear-filters').hidden = !used && !S.filters.find;
  const waiting = data.need_desk;
  if (!S.selected) {
    $('chat-empty').textContent = waiting
      ? `${waiting === 1 ? '1 chat needs' : `${waiting} chats need`} the desk. Start with the first free case.`
      : 'No chat needs the desk right now. Pick any chat to read it.';
  }
  const chats = data.chats.map((c) => ({ ...c, age: c.waited === null ? age(c.since, data.now) : waited(c.waited) }));
  if (!changed('list', [chats, S.selected])) return;
  const rows = [];
  let group = null;
  for (const c of chats) {
    if (c.group !== group) {
      group = c.group;
      rows.push(el('div', { class: 'group' }, data.groups[group]));
    }
    const stop = c.stop_waiting;
    rows.push(el('button', {
      type: 'button',
      class: `row ${c.id === S.selected ? 'selected' : ''} ${stop ? 'stop' : ''}`,
      'aria-current': c.id === S.selected && 'true',
      'data-id': c.id,
      onclick: () => select(c.id),
    },
    el('div', { class: 'line' },
      el('strong', {}, c.name || 'No name'), el('span', { class: 'code' }, c.awb), el('span', { class: 'age', title: c.waited === null ? null : 'Waiting time while the desk is open' }, c.age)),
    el('div', { class: `said ${c.last_from_customer ? 'customer' : ''}` },
      c.last_text ? `${c.last_from_customer ? '' : 'Sent: '}${c.last_text}` : 'No messages yet'),
    // A coloured tag only for what somebody has to act on. The rest is plain text.
    el('div', { class: 'facts' },
      stop && chip('STOP waiting', 'red'),
      !stop && c.maybe_stop && c.desk_reason !== 'stop_check' && chip('Maybe STOP', 'amber'),
      c.overridden && chip('STOP overridden', 'red'),
      c.desk_reason && chip(words('desk_reason', c.desk_reason), 'amber'),
      c.also.map((reason) => chip(words('desk_reason', reason))),
      c.overdue && chip('Overdue', 'red'),
      c.owner && chip(c.owner, 'blue'),
      c.test && chip('Test'),
      el('span', {}, [c.guesses.length > 0 && `Bot's guess: ${c.guesses.map((a) => ACT[a] || a).join(' or ')}`,
        c.attempt_no > 1 && `Attempt ${c.attempt_no}`, !c.desk_reason && words('state', c.phase), words('failure_reason', c.failure_reason),
        words('language', c.language), c.brand].filter(Boolean).join(', ')))));
  }
  const held = document.activeElement?.closest?.('#list .row')?.dataset.id; // the keyboard stays on its row
  $('list').replaceChildren(...(rows.length ? rows : [el('p', { class: 'empty note' }, S.filters.find
    ? `No chat has “${S.filters.find}” in its shipment number or name.` : 'No chat matches these filters.')]));
  if (held) $('list').querySelector(`[data-id="${held}"]`)?.focus({ preventScroll: true });
}

/* ---------- one chat ---------- */

// A narrow screen shows one part at a time: the list, the chat or the case. A wide one ignores this.
function pane(name) { $('view-chats').dataset.pane = name; }

function select(id) {
  if (S.view !== 'chats') show('chats');
  pane('chat');
  if (id === S.selected) return;
  if (S.selected) S.drafts.set(S.selected, $('reply').value);
  S.selected = id;
  S.chat = null;
  S.ending = null;
  S.undoing = false;
  S.drawn = { options: S.drawn.options, numbers: S.drawn.numbers };
  $('reply').value = S.drafts.get(id) || '';
  S.passing = S.reopening = null;
  $('note-form').reset();
  $('booking').reset();
  showOp();
  $('book-result').replaceChildren();
  $('timeline').replaceChildren();
  $('chat').hidden = true;
  $('side').hidden = true;
  $('chat-empty').hidden = false;
  $('chat-empty').textContent = 'Loading…';
  for (const row of $('list').querySelectorAll('.row')) {
    row.classList.toggle('selected', row.dataset.id === id);
    row.setAttribute('aria-current', String(row.dataset.id === id));
  }
  setPlace(true);
  refreshChat();
  if (S.tab === 'timeline') loadTimeline();
}

async function loadChat() {
  const id = S.selected;
  if (!id || S.view !== 'chats') return;
  let data;
  try {
    data = await api(`/conversations/${id}${S.chat ? '' : '?opened=true'}`);
  } catch (error) {
    if (error.status === 404) {
      S.selected = null;
      $('chat-empty').textContent = 'That chat no longer exists.';
    }
    throw error;
  }
  if (id !== S.selected) return; // another chat was picked meanwhile
  const first = !S.chat;
  S.chat = data;
  $('chat-empty').hidden = true;
  $('chat').hidden = false;
  $('side').hidden = false;
  drawHead(data);
  drawBanners(data);
  drawMessages(data, first);
  drawUntold(data);
  drawComposer(data);
  drawCard(data);
  drawNotes(data);
  drawBooking(data, first);
  drawPopup(data);
}

async function act(path, body, done) {
  const id = S.selected;
  try {
    const result = await api(`/conversations/${id}${path}`, body);
    const problem = result.warning || (result.ask && `${result.ask} Press Send again if it is right.`);
    toast(problem || done, Boolean(problem));
    return result;
  } catch (error) {
    toast(error.message, true);
    return null;
  } finally {
    refreshChat();
    refreshList();
    if (S.tab === 'timeline') loadTimeline();
  }
}

// A second click within a few seconds does it. A blocking confirm box could hide a STOP pop-up.
function twice(label, question, run, props) {
  let timer;
  const button = el('button', { type: 'button', ...props }, label);
  button.addEventListener('click', () => {
    if (button.dataset.armed) {
      clearTimeout(timer);
      delete button.dataset.armed;
      button.textContent = label;
      run();
      return;
    }
    button.dataset.armed = '1';
    button.textContent = question;
    timer = setTimeout(() => { delete button.dataset.armed; button.textContent = label; }, 5000);
  });
  return button;
}

function drawHead(data) {
  const c = data.chat;
  if (!c.mine || data.stop) S.ending = S.passing = null;
  if (!data.can_reopen) S.reopening = false;
  const mayCall = c.mine && !c.opted_out && !data.stop && data.customer.phone;
  if (!mayCall || shownPhone?.id !== c.id) hidePhone();
  if (!c.opted_out) S.undoing = false;
  if (!changed('head', [c, data.customer, Boolean(data.stop), data.call, S.ending, S.undoing, S.passing, S.reopening,
    data.colleagues, data.can_reopen, S.me?.role])) return;
  const button = (label, run, props) => el('button', { type: 'button', onclick: run, ...props }, label);
  const epoch = () => ({ epoch: S.chat.chat.epoch });
  const actions = [];
  if (!c.opted_out && !c.mine) {
    const takeOver = () => act('/takeover', epoch(), 'You have this chat.');
    const props = { class: 'primary', disabled: Boolean(data.stop) };
    if (data.can_reopen) {
      actions.push(button('Open the case again', () => { S.reopening = !S.reopening; drawHead(S.chat); },
        { ...props, 'aria-expanded': String(Boolean(S.reopening)) }));
    } else actions.push(c.owner
      ? twice(`Take over from ${c.owner}`, `Click again to take it from ${c.owner}`, takeOver, props)
      : button('Take over', takeOver, props));
  }
  if (!c.opted_out && c.mine) {
    const back = () => act('/handback', epoch(), 'Opted out.');
    const end = () => act('/close', epoch(), 'Opted out.');
    const ask = (path) => () => { S.ending = S.ending === path ? null : path; drawHead(S.chat); };
    const props = { disabled: Boolean(data.stop) };
    if (c.override_by) {
      // After a STOP override the bot may never message them again, so letting go opts them out.
      const sure = 'Click again: this opts them out';
      actions.push(twice('Hand back (opts them out)', sure, back, props),
        twice('Close (opts them out)', sure, end, props));
    } else {
      if (!c.stop_undone) actions.push( // the bot never writes there again
        c.unreadable // the bot would be stuck at the next message again
          ? twice('Hand back to the bot', 'The bot cannot read this language. Click again', ask('/handback'), props)
          : button('Hand back to the bot', ask('/handback'), { ...props, 'aria-expanded': String(S.ending === '/handback') }));
      actions.push(
        button('Pass on', () => { S.passing = !S.passing; drawHead(S.chat); }, { ...props, 'aria-expanded': String(Boolean(S.passing)) }),
        button('Close case', ask('/close'), { ...props, 'aria-expanded': String(S.ending === '/close') }));
    }
  }
  if (!c.opted_out) {
    actions.push(twice('Opt out', 'Click again to opt out for good',
      () => act('/opt-out', {}, 'Opted out.'), { class: 'danger' }));
  }
  if (c.opted_out && S.me?.role === 'manager') {
    actions.push(button('Take the opt-out back', () => { S.undoing = !S.undoing; drawHead(S.chat); },
      { 'aria-expanded': String(Boolean(S.undoing)) }));
  }
  actions.push(el('a', {
    class: 'link', href: c.customer_url, target: '_blank', rel: 'noopener noreferrer',
  }, 'Open the customer page'));
  const path = S.ending;
  const ending = path && el('div', { class: 'actions', role: 'group', 'aria-label': 'What happened?' },
    el('p', { class: 'ask' }, `${path === '/close' ? 'Close' : 'Hand back'}: what happened?`,
      c.silent && (path === '/close' ? ' This customer has heard nothing from us yet, and will not if you close.'
        : ' The bot will now send its first message.')),
    Object.entries(HAPPENED).map(([happened, label]) => button(label, () => {
      S.ending = null;
      const seen = S.chat.messages.at(-1)?.seq || 0; // the server refuses if the customer has just written more
      act(path, { ...epoch(), happened, seen }, { '/handback': 'Handed back to the bot.', '/close': 'Case closed.' }[path]);
    })));
  $('chat-head').replaceChildren(
    el('div', { class: 'ways' },
      button('‹ All chats', () => pane('list'), { class: 'back' }),
      button('Case and booking ›', () => pane('case'), { class: 'back case' })),
    el('div', { class: 'line' },
      el('h2', {}, data.customer.name || 'No name'),
      el('span', { class: 'code' }, c.awb),
      el('span', {}, [c.brand, words('language', c.language), data.customer.phone].filter(Boolean).join(', ')),
      mayCall && (shownPhone ? shownPhone.node : phoneButton())),
    el('div', { class: 'line' },
      c.test && chip('Test'),
      chip(c.desk_reason ? words('desk_reason', c.desk_reason) : words('state', c.phase),
        c.desk_reason ? 'amber' : ''),
      chip(c.owner ? (c.mine ? 'You have it' : `${c.owner} has it`) : 'Bot has it', c.owner ? 'blue' : ''),
      data.call && chip(data.call.by ? `On a call with ${data.call.by}` : 'Calling now', 'green')),
    el('div', { class: 'actions' }, actions), ending || '', c.opted_out && S.undoing ? undoForm() : '',
    S.passing ? passForm(data) : '', S.reopening ? reopenForm() : '');
}

// Gives my case to a colleague, or back to the list for whoever is free.
function passForm(data) {
  const to = el('select', { 'aria-label': 'Who gets the case' }, el('option', { value: '' }, 'Whoever takes it first'),
    data.colleagues.map((name) => el('option', { value: name }, name)));
  const note = el('input', { maxlength: 1000, autocomplete: 'off' });
  return el('form', {
    class: 'undo',
    onsubmit: async (event) => {
      event.preventDefault();
      const body = { epoch: S.chat.chat.epoch, to: to.value || null, note: note.value };
      if (await act('/pass', body, to.value ? `Passed on to ${to.value}.` : 'Free for everybody.')) S.passing = null;
    },
  },
  el('label', {}, 'Who gets the case? ', to), el('label', {}, 'What should they know? (a note, not for the customer)', note),
  el('button', { class: 'primary' }, 'Pass on'));
}

function reopenForm() {
  const reason = el('input', { maxlength: 300, autocomplete: 'off', required: true });
  return el('form', {
    class: 'undo',
    onsubmit: async (event) => {
      event.preventDefault();
      if (await act('/reopen', { epoch: S.chat.chat.epoch, reason: reason.value }, 'Open again. You have this case.')) S.reopening = false;
    },
  },
  el('label', {}, 'Why is the case open again?', reason), el('button', { class: 'primary' }, 'Open the case again'));
}

// The full number stays for a minute, for this chat only. Losing the chat, a STOP or another chat takes it away.
let shownPhone = null;

function hidePhone() {
  if (!shownPhone) return;
  clearTimeout(shownPhone.timer);
  shownPhone.node.replaceWith(phoneButton());
  shownPhone = null;
}

function phoneButton() {
  return el('button', {
    type: 'button', class: 'link', onclick: showPhone, title: 'Every look is written down with your name',
  }, 'Show number');
}

async function showPhone() {
  const id = S.selected;
  try {
    const { phone } = await api(`/conversations/${id}/phone`, {});
    if (id !== S.selected) return; // another chat was picked meanwhile
    hidePhone();
    shownPhone = { id, node: el('a', { class: 'code', href: `tel:${phone}` }, phone), timer: setTimeout(hidePhone, 60000) };
    S.drawn.head = null;
    drawHead(S.chat);
  } catch (error) { toast(error.message, true); }
}

function drawNotes(data) {
  if (!changed('notes', data.notes)) return;
  $('notes').replaceChildren(...data.notes.map((n) => el('li', {},
    el('div', { class: 'meta' }, el('span', {}, n.by), el('span', {}, when(n.at))), el('div', { class: 'body' }, n.text))));
}

// Managers only. An opt-out by mistake: the chat becomes theirs, and the reason stays in the report.
function undoForm() {
  const reason = el('input', { name: 'reason', maxlength: 300, autocomplete: 'off', required: true });
  const asked = el('input', { type: 'checkbox', name: 'asked', required: true });
  return el('form', {
    class: 'undo',
    onsubmit: async (event) => {
      event.preventDefault();
      if (await act('/undo-opt-out', { reason: reason.value, asked: asked.checked }, 'Taken back. You have this chat.')) S.undoing = false;
    },
  },
  el('label', {}, 'How did the customer ask for it?', reason),
  el('label', { class: 'tick' }, asked, ' The customer asked us to write to them again'),
  el('p', { class: 'note' }, 'The courier system keeps its own STOP and refuses every change for this parcel. The bot stays out of this chat.'),
  el('button', { class: 'danger' }, 'Take the opt-out back'));
}

function optedOutBy(actor) {
  if (actor === 'customer') return 'The customer said STOP.';
  if (actor && actor.startsWith('human:')) return `${actor.slice(6)} opted this customer out.`;
  return 'No one answered in time, so this customer was opted out.';
}

function drawBanners(data) {
  const c = data.chat;
  const banners = [];
  if (c.opted_out) banners.push(['red', `Opted out. ${optedOutBy(c.opted_out_by)} Nobody can message them.`]);
  else if (data.stop) banners.push(['red', 'This customer asked to stop. The reply box is locked.']);
  if (c.override_by && !c.opted_out) {
    banners.push(['red', `${c.override_by} kept chatting after a STOP, and management can see it. ` +
      'The bot will never message this customer again: handing back or closing opts them out.']);
  }
  if (c.maybe_stop && !data.stop) {
    banners.push(['amber', 'Maybe STOP. Read the last message before you write. If they meant stop, choose Opt out.']);
  }
  for (const text of data.card.warnings) banners.push(['amber', text]);
  if (changed('banners', banners)) {
    $('banners').replaceChildren(...banners.map(([colour, text]) => el('p', { class: `note ${colour}` }, text)));
  }
}

function readingText(r) {
  const what = r.status === 'ok' ? (r.acts.map((a) => ACT[a] || a).join(', ') || 'nothing')
    : { stop: ACT.opt_out, pause: 'may want us to stop', unsure: ACT.unsure }[r.status] || r.status;
  const slot = [DAY[r.day] || r.day, r.slot].filter(Boolean).join(' ');
  const checked = r.checked ? (r.right ? ' (checked: right)' : ' (checked: wrong)') : '';
  return `Understood: ${what}${slot ? `, ${slot}` : ''}${checked}`;
}

function drawMessages(data, first) {
  if (!changed('messages', data.messages)) return;
  const box = $('messages');
  const atEnd = first || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const draw = (m) => {
    const who = m.from === 'customer' ? 'Customer' : m.from === 'bot' ? 'Bot' : m.name;
    const under = [];
    const listed = m.buttons.every((label) => label.split(' / ').every((part) => m.text.includes(part)));
    if (!listed) under.push(...m.buttons.map((label) => chip(label))); // the text already names them
    if (m.reading) under.push(el('span', {}, readingText(m.reading)));
    const wrong = (m.from === 'bot' || m.reading) && (m.flagged ? [chip('Marked wrong', 'amber'), ' ', el('button', {
      type: 'button', class: 'link', onclick: () => act('/flag', { seq: m.seq, wrong: false }, 'The mark is gone.'),
    }, 'Take it back')] : el('button', {
      type: 'button', class: 'link wrong', onclick: () => act('/flag', { seq: m.seq }, 'Marked. It is now on the list to check.'),
    }, m.from === 'bot' ? 'Bot got this wrong' : 'Bot read this wrong'));
    return el('li', { class: `msg ${m.from === 'operator' ? 'own' : m.from} ${m.after_override ? 'after-override' : ''}` },
      el('div', { class: 'meta' }, el('span', {}, who), el('span', {}, when(m.at)),
        m.after_override && chip('Sent after a STOP', 'red'), wrong),
      el('div', { class: 'body' }, m.text),
      under.length > 0 && el('div', { class: 'under' }, under));
  };
  // Only what is new is put on the page, so a screen reader reads out new messages and not the whole chat again
  const items = data.chat.older ? [{ older: data.chat.older }, ...data.messages] : data.messages;
  if (first) box.replaceChildren();
  items.forEach((m, n) => {
    const key = JSON.stringify(m), there = box.children[n];
    if (there?.key === key) return;
    const node = m.older ? el('li', { class: 'note' }, `${m.older} older messages are not shown here.`) : draw(m);
    node.key = key;
    if (there) there.replaceWith(node); else box.append(node);
  });
  while (box.children.length > items.length) box.lastChild.remove();
  if (atEnd) box.scrollTop = box.scrollHeight;
}

// A change is recorded and the customer does not know it. The words are ready, and the operator sends them.
function drawUntold(data) {
  const ready = data.untold;
  $('untold').hidden = !ready || Boolean(data.reply_locked);
  if (!ready || !changed('untold', ready)) return;
  const use = () => { $('reply').value = ready.text; $('reply').focus(); };
  if (!$('reply').value) $('reply').value = ready.text; // never over something half written
  $('untold').replaceChildren(el('span', {}, 'The customer has not been told yet.'),
    el('button', { type: 'button', onclick: use }, 'Use the ready words'));
}

function drawComposer(data) {
  const locked = data.reply_locked;
  $('reply').disabled = Boolean(locked);
  $('send').disabled = Boolean(locked);
  $('composer').classList.toggle('locked', Boolean(locked));
  $('composer').classList.toggle('shut', Boolean(locked) && !$('reply').value); // never hides something half written
  $('reply-note').textContent = locked || `${TOUCH ? '' : 'Ctrl or ⌘ + Enter sends. '}The customer sees exactly this.`;
}

function block(title, ...content) {
  return el('div', { class: 'block' }, el('h3', {}, title), content);
}

const bullets = (items, kind) => el('ul', { class: kind }, items.map((item) => el('li', {}, item)));

function drawCard(data) {
  const { card, shipment: s, chat: c } = data;
  if (!changed('card', [card, s, c.phase])) return;
  const address = [s.address.line1, s.address.landmark, s.address.city, s.address.pincode]
    .filter(Boolean).join(', ');
  const cash = s.payment_mode === 'COD';
  const same = (s.courier_remark || '').toLowerCase() === (s.failure_reason || '').toLowerCase();
  const rows = [
    ['Failed', `${s.failure_reason}, ${when(s.attempted_at)}`],
    ['Attempt', s.attempt_no],
    ['Courier said', same ? '' : s.courier_remark],
    ['Address', address],
    ['Payment', cash ? '' : { PREPAID: 'Paid online', PREPAID_PENDING: 'Online, payment link sent' }[s.payment_mode] ||
      s.payment_mode],
  ].filter(([, value]) => value);
  $('card').replaceChildren(...[
    el('div', { class: 'next' }, el('h3', {}, 'Next step'), el('p', {}, card.next), el('p', { class: 'why' }, card.why),
      card.also.length > 0 && el('p', { class: 'why' }, `Also: ${card.also.map((r) => words('desk_reason', r)).join(', ')}`)),
    c.desk_reason && card.heard && el('div', { class: 'heard' }, el('h3', {}, 'The customer wrote'),
      el('blockquote', {}, card.heard.text),
      card.heard.why && el('p', {}, card.heard.why),
      card.heard.guesses.length > 0 && el('p', { class: 'note' }, "Bot's guess, not confirmed: ",
        card.heard.guesses.map((a) => ACT[a] || a).join(', or '),
        (card.heard.day || card.heard.slot) && ` (${[DAY[card.heard.day] || card.heard.day, card.heard.slot].filter(Boolean).join(' ')})`)),
    // The same label as on the customer's page
    el('section', { class: 'parcel' },
      el('div', { class: 'parcel-what' }, el('h2', {}, `${c.brand || ''} ${s.item_name || 'parcel'}`.trim()),
        el('p', {}, 'Shipment ', el('strong', { class: 'code' }, c.awb))),
      cash && el('p', { class: 'parcel-cash' }, el('strong', {}, rupees(s.cod_amount)), el('span', {}, 'cash on delivery')),
      el('p', { class: `parcel-state ${{ BOOKED: 'green', RETURNING: 'green', OPTED_OUT: 'red' }[c.phase] || 'amber'}` },
        words('state', c.phase))),
    el('dl', { class: 'block' }, rows.map(([k, v]) => [el('dt', {}, k), el('dd', {}, String(v))])),
    card.done.length > 0 && block('Done', bullets(card.done, 'done')),
    card.not_done.length > 0 && block('Still open', bullets(card.not_done, 'open'))].filter(Boolean)); // replaceChildren would print "false"
}

/* ---------- booking ---------- */

function showOp() {
  const op = $('booking').elements.op.value;
  for (const part of $('booking').querySelectorAll('[data-op]')) part.hidden = part.dataset.op !== op;
  if (S.chat) $('brand-note').hidden = !S.chat.booking.brand_blocks.includes(op);
  pincodeNote();
}

function pincodeNote() {
  const old = S.chat?.shipment.address || {};
  const typed = $('booking').elements.pincode.value.trim();
  const moved = typed.length === 6 && old.pincode && typed.slice(0, 3) !== old.pincode.slice(0, 3);
  $('pin-note').hidden = !moved;
  if (moved) {
    $('pin-note').textContent = `This pincode is in another area (${old.pincode.slice(0, 3)} to ` +
      `${typed.slice(0, 3)}). The courier keeps the old city${old.city ? `, ${old.city}` : ''}. Check with them.`;
  }
}

function drawBooking(data, first) {
  const form = $('booking');
  const { locked, slots } = data.booking;
  $('book-locked').textContent = locked || '';
  $('book-locked').hidden = !locked;
  $('recheck').hidden = !data.booking.stuck;
  $('recheck').disabled = S.booking;
  for (const control of form.elements) control.disabled = Boolean(locked) || S.booking;
  if (changed('slots', slots)) {
    const picked = form.elements.slot.value;
    form.elements.slot.replaceChildren(el('option', { value: '' }, 'Pick one'),
      ...slots.map((s) => el('option', { value: `${s.date} ${s.slot}` }, s.label)));
    form.elements.slot.value = picked;
  }
  if (first) {
    form.elements.line1.value = data.shipment.address.line1;
    form.elements.landmark.value = data.shipment.address.landmark;
    form.elements.pincode.value = data.shipment.address.pincode;
    showOp();
  }
}

// A change the courier never confirmed. This only looks it up, so it can never book twice.
async function recheck() {
  const id = S.selected;
  const result = $('book-result');
  S.booking = true;
  $('recheck').disabled = true;
  result.replaceChildren(el('p', { class: 'note' }, 'Checking…'));
  try {
    const done = await api(`/conversations/${id}/recheck`, { epoch: S.chat.chat.epoch });
    const colour = done.state === 'succeeded' ? 'green' : 'amber';
    if (id === S.selected) result.replaceChildren(el('p', { class: `note ${colour}` }, done.message));
  } catch (error) {
    if (id === S.selected) result.replaceChildren(el('p', { class: 'note red' }, error.message));
  } finally {
    S.booking = false;
    refreshChat();
    refreshList();
    if (S.tab === 'timeline') loadTimeline();
  }
}

async function book(event) {
  event.preventDefault();
  const form = $('booking').elements;
  const op = form.op.value;
  const [day, slot] = form.slot.value.split(' ');
  const payload = {
    reattempt: { date: day || '', slot: slot || '' },
    address: { line1: form.line1.value, landmark: form.landmark.value, pincode: form.pincode.value },
    payment_mode: {},
    rto: { reason: form.reason.value },
  }[op];
  const id = S.selected;
  const result = $('book-result');
  S.booking = true;
  form['agreed'].disabled = true;
  $('book-button').disabled = true;
  result.replaceChildren(el('p', { class: 'note' }, 'Sending…'));
  try {
    const done = await api(`/conversations/${id}/actions`,
      { op, payload, agreed: form.agreed.checked, epoch: S.chat.chat.epoch });
    const colour = { succeeded: 'green', rejected: 'red', refused: 'amber', unknown: 'amber' }[done.state];
    if (id === S.selected) {
      result.replaceChildren(el('p', { class: `note ${colour}` }, done.message),
        done.payment_link ? el('p', { class: 'note' }, `Payment link: ${done.payment_link}`) : '');
      form.agreed.checked = false;
    }
  } catch (error) {
    if (id === S.selected) result.replaceChildren(el('p', { class: 'note red' }, error.message));
  } finally {
    S.booking = false;
    refreshChat();
    refreshList();
    if (S.tab === 'timeline') loadTimeline();
  }
}

/* ---------- timeline ---------- */

const SOURCE = { courier: 'Courier system', ledger: 'Our write ledger' }; // our own steps say "Our app" in plain text
const INSIDE = new Set(['seq', 'template', 'version', 'revision', 'after', 'key']); // for the logs, not for people

// "attempt 1, reason ADDRESS_ISSUE" from our own entries, or one code from the courier's, in plain words
function plain(detail) {
  const word = (code) => ['failure_reason', 'desk_reason'].map((f) => words(f, code)).find((w) => w !== code)
    || String(code).replaceAll('_', ' ');
  return (detail || '').split(', ').map((part) => {
    const [name, ...rest] = part.split(' ');
    if (!rest.length) return word(name);
    if (INSIDE.has(name)) return '';
    return ['reason', 'op', 'why', 'state', 'proof', 'code'].includes(name) ? word(rest.join(' ')) : part;
  }).filter(Boolean).join(', ');
}

async function loadTimeline() {
  const id = S.selected;
  if (!id) return;
  $('timeline-of').textContent = 'Loading…';
  let data;
  try {
    data = await api(`/conversations/${id}/timeline`);
  } catch (error) {
    $('timeline-of').textContent = error.message;
    return;
  }
  if (id !== S.selected) return;
  $('timeline-of').textContent = 'Oldest first';
  $('timeline-problem').hidden = !data.courier_problem;
  $('timeline-problem').textContent = data.courier_problem || '';
  $('timeline').replaceChildren(...data.entries.map((e) => {
    let detail = plain(e.detail);
    if (e.source === 'ledger') {
      detail = [e.state.replace('_', ' '), `tries ${e.tries}`, `key …${e.key}`,
        `proof: ${e.proof ? e.proof.replaceAll('_', ' ') : 'none'}`, e.code,
        (e.by || '').replace(/^message:/, 'yes in message ').replace(/^(human|operator):/, 'by ')].filter(Boolean).join(', ');
    }
    return el('li', { class: e.source },
      el('div', { class: 'meta' }, el('span', {}, when(e.at)), SOURCE[e.source] && chip(SOURCE[e.source], e.source === 'courier' ? 'blue' : ''),
        e.source === 'app' && el('span', {}, `Our app${/^(|tms|.*:.*)$/.test(e.by || '') ? '' : `, ${e.by}`}`)),
      el('div', {}, e.title),
      detail ? el('div', { class: 'note' }, detail) : null);
  }));
}

/* ---------- the STOP pop-up ---------- */

function drawPopup(data) {
  const c = data.chat;
  const wasMine = S.open === c.id;
  S.open = c.mine && !c.opted_out ? c.id : null;
  if (data.stop) {
    if (S.popup !== c.id) setTimeout(() => $('popup').focus()); // the box, not a button: a key typed now must not answer
    S.popup = c.id;
    S.deadline = performance.now() + data.stop.seconds_left * 1000;
    $('popup').hidden = false;
    $('popup-ask').hidden = false;
    $('popup-done').hidden = true;
    $('popup-chat').textContent = [data.customer.name, c.awb].filter(Boolean).join(', ');
    $('popup-override').hidden = !data.stop.can_override;
    $('popup-note').textContent = c.mine ? '' : `${c.owner} runs this chat. Only they can override.`;
    tick();
  } else if (S.popup === c.id && c.opted_out) {
    finishPopup(optedOutBy(c.opted_out_by));
  } else if (wasMine && c.opted_out && c.opted_out_by === 'customer') { // overriding is off, so nobody was asked
    S.popup = c.id;
    $('popup').hidden = false;
    $('popup-chat').textContent = [data.customer.name, c.awb].filter(Boolean).join(', ');
    finishPopup(optedOutBy(c.opted_out_by));
  } else {
    closePopup(); // answered elsewhere, or another chat
  }
}

function finishPopup(text) {
  $('popup-ask').hidden = true;
  $('popup-done').hidden = false;
  $('popup-count').textContent = '';
  $('popup-outcome').textContent = `${text} The chat is closed.`;
}

function closePopup() {
  if (S.popup && $('popup').contains(document.activeElement)) setTimeout(() => $('reply').focus());
  S.popup = null;
  $('popup').hidden = true;
}

function tick() {
  if (!S.popup || $('popup-ask').hidden) return;
  const left = Math.max(0, Math.ceil((S.deadline - performance.now()) / 1000));
  $('popup-count').textContent = `${left} s`;
  $('popup-override').disabled = left === 0;
  if (left === 0) $('popup-note').textContent = 'Time is up. The server is opting the customer out…';
}

async function answerStop(path, done) {
  const id = S.popup;
  try {
    const seen = S.chat && S.chat.chat.id === id ? S.chat.messages.at(-1)?.seq : undefined;
    await api(`/conversations/${id}${path}`, path === '/stop-override' ? { seen } : {});
    toast(done);
    closePopup();
  } catch (error) {
    toast(error.message, true);
  }
  refreshChat();
  refreshList();
}

/* ---------- audio calls ---------- */

const TITLE = document.title;
const CALL_OVER = {
  customer: 'The customer hung up.',
  stop: 'The customer asked to stop, so the call was ended.',
  handover: 'This chat was handed over, so the call was ended.',
  lost: 'The connection to the customer was lost.',
  failed: 'The call did not connect. Write to the customer instead.',
};

function drawCalls() {
  const mine = S.call;
  const waiting = S.ringing.filter((r) => r.id !== mine?.id);
  document.title = waiting.length && !mine ? `Call from ${waiting[0].name || 'a customer'}` : S.title || TITLE;
  if (waiting.length && !mine) ringTone();
  if (!changed('calls', [mine && [mine.id, mine.live, mine.muted], waiting])) return;
  const possible = AudioCall.possible();
  $('calls').hidden = !mine && !waiting.length;
  $('calls').replaceChildren(
    ...(mine ? [el('div', { class: 'call on' },
      el('div', { class: 'line' }, el('strong', {}, `${mine.live ? 'On a call with' : 'Connecting to'} ${mine.name}`),
        el('span', { id: 'call-time', class: 'age' })),
      el('p', { class: 'note' }, 'Not recorded. If they ask to stop, press Opt out: it ends the call too.'),
      el('div', { class: 'actions' },
        el('button', { type: 'button', onclick: () => {
          mine.muted = !mine.muted;
          mine.audio?.mute(mine.muted);
          drawCalls();
        } }, mine.muted ? 'Unmute' : 'Mute'),
        el('button', { type: 'button', class: 'danger', onclick: () => hangUp('Call ended.', {}) }, 'End call')))] : []),
    ...waiting.map((r) => el('div', { class: 'call' },
      el('div', { class: 'line' }, el('strong', {}, `${r.name || 'A customer'} is calling`)),
      el('p', { class: 'note' }, `${r.awb}, ${r.brand}, ${r.language}`),
      r.kept_for && el('p', { class: 'note' }, `${r.kept_for} has this chat, so only they can answer.`),
      !possible && el('p', { class: 'note' }, 'This browser cannot take calls here. The console must be open on https.'),
      el('div', { class: 'actions' },
        el('button', { type: 'button', class: 'primary', disabled: Boolean(mine || r.kept_for || !possible),
          onclick: () => answerCall(r) }, 'Answer and take the chat'),
        el('button', { type: 'button', onclick: () => select(r.conversation_id) }, 'See the chat')))));
}

const ringTone = () => tones([[660, 0], [880, 0.22]]); // every time the list is read

let sounds;
function tones(notes) { // Browsers allow it after the first click
  try {
    sounds ||= new AudioContext();
    if (sounds.state !== 'running') return;
    for (const [note, at] of notes) {
      const tone = sounds.createOscillator(), level = sounds.createGain(), from = sounds.currentTime + at;
      tone.frequency.value = note;
      level.gain.setValueAtTime(0.12, from);
      level.gain.exponentialRampToValueAtTime(0.001, from + 0.2);
      tone.connect(level).connect(sounds.destination);
      tone.start(from);
      tone.stop(from + 0.2);
    }
  } catch { /* no sound: the panel and the page title still show it */ }
}

async function answerCall(r) {
  const mine = S.call = { id: r.id, chat: r.conversation_id, name: r.name || 'the customer' };
  drawCalls();
  select(r.conversation_id);
  try {
    const { offer, servers } = await api(`/calls/${r.id}`);
    if (S.call !== mine) return;
    mine.audio = new AudioCall(servers, {
      connected: () => {
        mine.live ||= Date.now();
        drawCalls();
      },
      failed: () => S.call === mine && hangUp(CALL_OVER.failed, { failed: true }, true),
    });
    const sdp = await mine.audio.answer(offer);
    if (S.call !== mine) return;
    await api(`/conversations/${mine.chat}/calls/${mine.id}/answer`, { sdp });
    mine.answered = true;
    if (S.call !== mine) endOnServer(mine, {}); // End was pressed a moment ago
  } catch (error) {
    if (S.call === mine) {
      hangUp(error.microphone ? 'Allow the microphone in the browser, then answer again.' : error.message, null, true);
    }
    return;
  }
  refreshChat();
  refreshList();
  while (S.call === mine) {
    await new Promise((done) => setTimeout(done, 2000));
    if (S.call !== mine) return;
    try {
      const now = await api(`/conversations/${mine.chat}/calls/${mine.id}/beat`, {});
      if (now.state === 'ended' && S.call === mine) hangUp(CALL_OVER[now.why] || 'Call ended.', null, now.why !== 'customer');
    } catch { /* no network: the next round tries again */ }
  }
}

function endOnServer(mine, body) {
  fetch(`/ops/api/conversations/${mine.chat}/calls/${mine.id}/end`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: true,
  }).catch(() => {});
}

function hangUp(text, tell, bad) {
  const mine = S.call;
  S.call = null;
  mine.audio?.close();
  if (tell && mine.answered) endOnServer(mine, tell);
  toast(text, bad);
  drawCalls();
  refreshChat();
  refreshList();
}

function callClock() {
  if (!S.call?.live || !$('call-time')) return;
  const s = Math.floor((Date.now() - S.call.live) / 1000);
  $('call-time').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/* ---------- numbers ---------- */

// One figure is one line: its name, the number, and what it means. So a column of numbers can be read downwards.
function figure(item) {
  const badge = item.level && chip(
    { red: '● Red', amber: '▲ Amber', ok: '✓ OK' }[item.level],
    { red: 'red', amber: 'amber', ok: 'green' }[item.level]);
  const number = /\d/.test(item.display);
  const share = item.display.endsWith('%') && el('span', { class: 'bar' }, el('i', {}));
  if (share) share.firstChild.style.width = item.display;
  const said = item.display === 'n/a' ? 'No data yet' : item.display[0].toUpperCase() + item.display.slice(1);
  return el('div', { class: `figure ${item.level || ''}`, 'data-key': item.key },
    el('h3', {}, item.label),
    el('div', { class: 'reads' },
      el('div', { class: number ? 'value' : 'value words' }, said, badge),
      share, item.counts && el('div', { class: 'note' }, item.counts)),
    el('div', { class: 'note' }, item.definition, item.levels && ` ${item.levels}`,
      item.report && S.me?.role === 'manager' && [' ',
        el('button', { type: 'button', class: 'link', onclick: () => show('overrides') }, 'Open the override report')]));
}

async function loadNumbers() {
  const data = await api('/metrics');
  const section = (title, items, note) => el('section', {}, el('h2', {}, title), note && el('p', { class: 'note' }, note),
    el('div', { class: 'figures' }, items.map(figure)));
  if (!changed('numbers', { ...data, at: 0 })) { // so a reader keeps their place
    $('numbers-at').textContent = when(data.at);
    return;
  }
  $('view-numbers').replaceChildren(
    el('p', { class: 'note' }, 'Live chats only, as of ', el('span', { id: 'numbers-at' }, when(data.at)),
      '. Prices are assumed until Finance gives real ones.'),
    section('Outcomes', data.outcomes),
    section('Waiting for a person', data.desk),
    section('Must stay at zero', data.zeros),
    section('The app itself', data.app),
    section('Cost', data.costs),
    section('Reader health', data.reader,
      'Amber and red levels are starting guesses. Below 50 messages a number is not judged.'),
    el('section', {}, el('h2', {}, 'Handoffs by reason'), data.handoffs_by_reason.length
      ? el('table', {}, el('tr', {}, el('th', {}, 'Reason'), el('th', {}, 'Chats')),
        data.handoffs_by_reason.map((r) => el('tr', {}, el('td', {}, r.reason), el('td', {}, String(r.chats)))))
      : el('p', { class: 'note' }, 'No chat has been handed to the desk yet.')));
}

/* ---------- the override report ---------- */

async function loadOverrides() {
  let data;
  try {
    data = await api('/overrides');
  } catch (error) {
    $('view-overrides').replaceChildren(el('p', { class: 'note red' }, error.message));
    return;
  }
  const rows = data.overrides.map((o) => el('tr', { class: o.reviewed_at ? '' : 'unseen' },
    el('td', {}, o.operator),
    el('td', { class: 'code' }, o.awb),
    el('td', {}, o.test ? 'Test' : 'Live'),
    el('td', {}, when(o.stop_at)),
    el('td', {}, when(o.override_at)),
    el('td', {}, String(o.messages_after)),
    el('td', {}, el('button', { type: 'button', class: 'link', onclick: () => select(o.conversation_id) }, 'Open the chat')),
    el('td', {}, o.reviewed_at
      ? `Seen by ${o.reviewed_by}, ${when(o.reviewed_at)}`
      : el('button', {
        type: 'button',
        onclick: async () => {
          try { await api(`/overrides/${o.id}/seen`, {}); } catch (error) { toast(error.message, true); }
          loadOverrides();
          refreshList();
        },
      }, 'Mark as seen'))));
  const { allowed, changed_by: by, changed_at: at } = data.switch;
  const flip = async () => {
    try {
      await api('/override-switch', { allowed: !allowed });
      toast(allowed ? 'Overriding is now off.' : 'Overriding is now on.');
    } catch (error) { toast(error.message, true); }
    loadOverrides();
  };
  const head = ['Operator', 'Shipment', 'Live or test', 'STOP at', 'Override at', 'Messages sent after', 'Chat', 'Review'];
  $('view-overrides').replaceChildren(
    el('h2', {}, 'Overriding a STOP'),
    el('div', { id: 'override-switch', class: 'switch' },
      el('p', {}, chip(allowed ? 'On' : 'Off', allowed ? 'red' : 'green'), ' ', allowed
        ? 'When a customer says STOP to an operator, a pop-up gives the operator 10 seconds to override it.'
        : 'When a customer says STOP, they are opted out at once, also in a chat an operator runs.'),
      el('p', { class: 'note' }, allowed
        ? 'If you switch it off, customers whose STOP was overridden can no longer be messaged.'
        : 'The client allows no exceptions to STOP. Switch this on only if their legal team agrees.'),
      twice(allowed ? 'Switch off' : 'Switch on', allowed ? 'Click again to switch off' : 'Legal agreed? Click again', flip),
      by && el('p', { class: 'note' }, `Last changed by ${by}, ${when(at)}`)),
    el('h2', {}, 'Override report'),
    el('p', { class: 'note' }, 'Every time an operator kept chatting after a customer asked to stop. Newest first. ' +
      'Rows are never edited or deleted. Operator names are the ones typed at login.'),
    rows.length
      ? el('div', { class: 'wide' }, el('table', {}, el('tr', {}, head.map((h) => el('th', {}, h))), rows))
      : el('p', {}, 'No overrides. Nobody has chatted on after a STOP.'),
    el('h2', {}, 'Wrote again after an opt-out'),
    el('p', { class: 'note' }, 'We send them nothing. If one of them says the STOP was a mistake, open the chat and take the opt-out back.'),
    table(['Shipment', 'Live or test', 'STOP at', 'Wrote at', 'What they wrote', 'Chat'], data.wrote_after.map((r) => [
      el('span', { class: 'code' }, r.awb), r.test ? 'Test' : 'Live', when(r.stop_at), when(r.wrote_at), r.text, openChat(r)]),
    'Nobody has written after an opt-out.'),
    el('h2', {}, 'Opt-outs taken back'),
    table(['Manager', 'Shipment', 'Live or test', 'STOP at', 'Taken back at', 'Why', 'Chat'], data.undone.map((r) => [
      r.manager, el('span', { class: 'code' }, r.awb), r.test ? 'Test' : 'Live', when(r.stop_at), when(r.undone_at), r.reason, openChat(r)]),
    'None.'));
}

const openChat = (row) => el('button', { type: 'button', class: 'link', onclick: () => select(row.conversation_id) }, 'Open the chat');

function table(head, rows, none) {
  if (!rows.length) return el('p', {}, none);
  return el('div', { class: 'wide' }, el('table', {}, el('tr', {}, head.map((h) => el('th', {}, h))),
    rows.map((cells) => el('tr', {}, cells.map((cell) => el('td', {}, cell))))));
}

/* ---------- who may use the desk, admins only ---------- */

async function loadPeople() {
  const data = await api('/people');
  const change = async (body, done) => {
    try {
      await api('/people', body);
      toast(done);
    } catch (error) { toast(error.message, true); }
    loadPeople();
  };
  const email = el('input', { name: 'email', type: 'email', maxlength: 100, required: true, placeholder: 'name@dellivery.com', 'aria-label': 'Email address' });
  $('view-people').replaceChildren(
    el('h2', {}, 'Who may use the desk'),
    el('p', { class: 'note' }, 'Everybody with an address that ends in @dellivery.com and the desk password may enter. Nobody checks that an ' +
      'address belongs to the person. After you block somebody, also change the password: they could type another address.'),
    el('form', {
      class: 'actions',
      onsubmit: (event) => {
        event.preventDefault();
        change({ email: email.value, blocked: true }, 'Blocked.');
      },
    }, email, el('button', { class: 'danger' }, 'Block this address')),
    table(['Address', 'Role', 'Last login', 'Last change', ''], data.people.map((p) => [
      p.email, p.blocked ? chip('Blocked', 'red') : p.admin ? 'Admin' : 'Desk', when(p.last_login_at) || 'Never',
      p.changed_by ? `${p.changed_by}, ${when(p.changed_at)}` : '',
      p.fixed ? '' : el('div', { class: 'actions' }, p.blocked
        ? el('button', { type: 'button', onclick: () => change({ email: p.email, blocked: false }, 'Allowed again.') }, 'Allow again')
        : [twice('Block', 'Click again to block', () => change({ email: p.email, blocked: true }, 'Blocked. They are logged out.'), { class: 'danger' }),
          el('button', { type: 'button', onclick: () => change({ email: p.email, admin: !p.admin }, 'Saved.') }, p.admin ? 'No longer an admin' : 'Make an admin')]),
    ]), 'Nobody has logged in yet.'));
}

/* ---------- checking the reader ---------- */

async function loadCheck() {
  const data = await api('/readings');
  const option = (value, label) => el('option', { value }, label ?? value);
  const items = data.readings.map((r) => {
    const save = async (body) => { // the bot's own answer shows only now, so it cannot lead anyone
      try {
        const { right, read_as: read } = await api(`/readings/${r.message_id}/label`, body);
        const slot = [DAY[read.day] || read.day, read.slot].filter(Boolean).join(' ');
        toast(`Saved. The bot understood: ${ACT[read.act] || read.act}${slot ? `, ${slot}` : ''}. ${right ? 'The same.' : 'Not the same.'}`);
        loadCheck();
      } catch (error) {
        toast(error.message, true);
      }
    };
    const actPick = el('select', { 'aria-label': 'What they meant' }, option('', 'What did they mean?'), data.acts.map((a) => option(a, ACT[a] || a)));
    const dayPick = el('select', { 'aria-label': 'Day' }, option('', 'No day'), data.days.map((d) => option(d, DAY[d] || d)));
    const slotPick = el('select', { 'aria-label': 'Slot' }, option('', 'No slot'), data.slots.map((s) => option(s)));
    const fix = el('div', { class: 'actions' }, actPick, dayPick, slotPick, el('button', {
      type: 'button',
      onclick: () => !actPick.value ? toast('Pick what they meant first.', true) : save({ act: actPick.value, day: dayPick.value || null, slot: slotPick.value || null }),
    }, 'Save'));
    return el('li', { class: 'reading' },
      el('div', { class: 'body' }, r.text),
      r.flagged && el('div', { class: 'note' }, chip('Marked wrong by the desk', 'amber')),
      fix,
      el('div', { class: 'actions' },
        el('button', { type: 'button', class: 'link', onclick: () => select(r.conversation_id) }, 'Open the chat'),
        el('span', { class: 'note' }, `${words('language', r.language)}, `, el('span', { class: 'code' }, r.awb))));
  });
  $('view-check').replaceChildren(
    el('h2', {}, 'What did these customers mean?'),
    el('p', { class: 'note' }, `${data.waiting} waiting. The list has every possible STOP, every booking until 234 are done, ` +
      'and a sample of the rest. You see what the bot understood after you save.'),
    items.length ? el('ol', { class: 'readings' }, items) : el('p', {}, 'Nothing to check right now.'));
}

/* ---------- views and events ---------- */

const PAGES = { numbers: loadNumbers, overrides: loadOverrides, check: loadCheck, people: loadPeople };
let pageTimer;

function show(view) {
  S.view = view;
  setPlace(true);
  for (const button of document.querySelectorAll('[data-view]')) {
    button.setAttribute('aria-current', button.dataset.view === view ? 'page' : 'false');
  }
  for (const name of ['chats', 'numbers', 'check', 'overrides', 'people']) $(`view-${name}`).hidden = name !== view;
  clearInterval(pageTimer);
  if (view === 'chats') refreshChat();
  else {
    const load = () => PAGES[view]().catch((error) => toast(error.message, true));
    load();
    if (view !== 'check' && view !== 'people') pageTimer = setInterval(load, 15000);
  }
}

const refreshList = poller(loadList, 3000);
const refreshChat = poller(loadChat, 1000);

for (const button of document.querySelectorAll('[data-view]')) {
  button.addEventListener('click', () => show(button.dataset.view));
}
$('override-alert').addEventListener('click', () => show('overrides'));

$('filters').addEventListener('submit', (event) => event.preventDefault());
$('filters-open').addEventListener('click', () => {
  const open = $('filters-more').hidden;
  $('filters-more').hidden = !open;
  $('filters-open').setAttribute('aria-expanded', String(open));
});
let typing;
$('filters').elements.find.addEventListener('input', (event) => { // after a short rest, not on every letter
  clearTimeout(typing);
  typing = setTimeout(() => {
    S.filters.find = event.target.value.trim();
    S.page = 1;
    refreshList();
  }, 250);
});
$('filters').addEventListener('change', (event) => {
  if (event.target.name === 'find') return;
  S.filters[event.target.name] = event.target.value;
  event.target.classList.toggle('on', Boolean(event.target.value));
  S.page = 1;
  setPlace();
  refreshList();
});
$('clear-filters').addEventListener('click', () => {
  S.filters = {};
  S.page = 1;
  setPlace();
  $('filters').elements.find.value = '';
  for (const select of $('filters').querySelectorAll('select')) {
    select.value = '';
    select.classList.remove('on');
  }
  refreshList();
});
$('prev').addEventListener('click', () => { S.page -= 1; setPlace(); refreshList(); $('list').scrollTop = 0; });
$('next').addEventListener('click', () => { S.page += 1; setPlace(); refreshList(); $('list').scrollTop = 0; });

$('composer').addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = $('reply').value;
  if (!text.trim() || !S.chat) return;
  const id = S.selected;
  $('send').disabled = true;
  const sent = await act('/messages', { text, epoch: S.chat.chat.epoch, sure: S.sure === text }, 'Sent.');
  S.sure = sent?.ask ? text : null; // the same text a second time goes out
  if (sent?.ok) {
    S.drafts.delete(id);
    if (id === S.selected) $('reply').value = '';
  }
});
$('reply').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) $('composer').requestSubmit();
});

function openTab(name) {
  S.tab = name;
  for (const tab of document.querySelectorAll('[data-tab]')) {
    tab.setAttribute('aria-selected', String(tab.dataset.tab === name));
    $(`tab-${tab.dataset.tab}`).hidden = tab.dataset.tab !== name;
  }
  if (name === 'timeline') loadTimeline();
  setPlace();
}
for (const tab of document.querySelectorAll('[data-tab]')) {
  tab.addEventListener('click', () => openTab(tab.dataset.tab));
}
$('note-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const field = $('note-form').elements.text;
  if (await act('/notes', { text: field.value }, 'Note saved.')) field.value = '';
});
$('side-back').addEventListener('click', () => pane('chat'));
$('timeline-refresh').addEventListener('click', loadTimeline);
$('booking').addEventListener('submit', book);
$('booking').addEventListener('input', (event) => {
  if (event.target.name === 'op') { showOp(); $('book-result').replaceChildren(); }
  if (event.target.name === 'pincode') pincodeNote();
});

$('popup-optout').addEventListener('click', () => answerStop('/opt-out', 'Opted out and closed.'));
$('recheck').addEventListener('click', recheck);
$('popup-override').addEventListener('click', () => answerStop('/stop-override', 'Override recorded and reported to management.'));
$('popup-close').addEventListener('click', closePopup);
setInterval(tick, 200);
setInterval(callClock, 500);
window.addEventListener('pagehide', () => {
  keep();
  if (S.call?.answered) endOnServer(S.call, {});
});
window.addEventListener('popstate', () => goTo(location.hash));
document.querySelector('.top form').addEventListener('submit', () => { // logging out on purpose leaves nothing behind
  S.leaving = true;
  try { sessionStorage.removeItem('desk'); } catch { /* nothing was kept */ }
});

comeBack();
