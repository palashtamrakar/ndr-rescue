// A real audio call between two separate Chrome windows, one as the customer and one as the desk. Chrome's own
// test microphone beeps, and each side measures the sound it receives. Needs Chrome and Node 22 or later.
//   OPS_PASSWORD=... node tools/call_check.mjs http://localhost:8010 <customer link> <second customer link> [folder]
// The app must run on invented data: this answers chats and opts one customer out.
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [site, first, second, folder] = process.argv.slice(2);
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const opened = [];

async function browser(port, width, height) {
  const profile = mkdtempSync(join(tmpdir(), 'call-check-'));
  const run = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--no-first-run', '--mute-audio',
    `--window-size=${width},${height}`, 'about:blank'], { stdio: 'ignore' });
  opened.push(() => new Promise((done) => {
    run.once('exit', () => { rmSync(profile, { recursive: true, force: true, maxRetries: 5 }); done(); });
    run.kill();
  }));
  for (let n = 0; n < 50; n += 1) {
    try { await fetch(`http://127.0.0.1:${port}/json/version`); return port; } catch { await wait(200); }
  }
  throw new Error('Chrome did not start');
}

async function page(port, address) {
  const tab = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
  const socket = new WebSocket(tab.webSocketDebuggerUrl), answers = new Map(), errors = [];
  await new Promise((done) => socket.addEventListener('open', done));
  let id = 0;
  socket.addEventListener('message', (event) => {
    const data = JSON.parse(event.data);
    if (data.id) answers.get(data.id)(data);
    if (data.method === 'Runtime.exceptionThrown') errors.push(data.params.exceptionDetails.exception?.description);
  });
  const send = (method, params = {}) => new Promise((done) => {
    id += 1;
    answers.set(id, done);
    socket.send(JSON.stringify({ id, method, params }));
  });
  await send('Runtime.enable');
  await send('Page.enable');
  const open = async (to) => { await send('Page.navigate', { url: to }); await wait(1200); };
  const run = async (code) => {
    const { result } = await send('Runtime.evaluate',
      { expression: `(async () => (${code}))()`, awaitPromise: true, returnByValue: true, userGesture: true });
    if (result.exceptionDetails) throw new Error(`${code}: ${result.exceptionDetails.exception?.description}`);
    return result.result.value;
  };
  const until = async (code, seconds = 15) => {
    for (let n = 0; n < seconds * 5; n += 1) { if (await run(code)) return; await wait(200); }
    throw new Error(`waited ${seconds} s for: ${code}\n${await run('document.body.innerText.slice(0, 600)')}`);
  };
  const shot = async (name) => {
    if (!folder) return;
    const { result } = await send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(folder, name), Buffer.from(result.data, 'base64'));
  };
  await open(address);
  return { open, run, until, shot, errors };
}

// The loudness this page has received in total. It grows while sound arrives, and stands still when it is muted.
const heard = (audio) => `[...(await ${audio}.link.getStats()).values()]
  .filter((s) => s.type === 'inbound-rtp').map((s) => s.totalAudioEnergy)[0] || 0`;
async function louder(who, audio) {
  const before = await who.run(heard(audio));
  await wait(2500);
  return (await who.run(heard(audio))) - before;
}
const press = (text) => `[...document.querySelectorAll('button')]
  .find((b) => b.offsetParent && !b.disabled && b.textContent.trim() === ${JSON.stringify(text)}).click() || true`;
const shows = (text) => `document.body.innerText.includes(${JSON.stringify(text)})`;

let bad = 0;
function check(what, good, detail = '') {
  if (!good) bad += 1;
  console.log(`${good ? 'ok  ' : 'FAIL'} ${what}${detail === '' ? '' : `: ${detail}`}`);
}

try {
  const [phones, desks] = await Promise.all([browser(9341, 420, 780), browser(9342, 1440, 860)]);
  const [customer, missed, desk] = await Promise.all(
    [page(phones, new URL(first, site).href), page(phones, new URL(second, site).href), page(desks, `${site}/ops`)]);
  const status = await desk.run(`(await fetch('/ops/login', { method: 'POST', body: new URLSearchParams(
    { email: 'fatima@dellivery.com', password: ${JSON.stringify(process.env.OPS_PASSWORD)} }) })).status`);
  check('the desk is logged in', status === 200, status);
  await desk.open(`${site}/ops`);

  await missed.until('document.getElementById("call")?.hidden === false');
  await missed.run('document.getElementById("call").click() || true');
  const missedAt = Date.now();

  await customer.until('document.getElementById("call")?.hidden === false');
  await customer.shot('1-customer-before.png');
  await customer.run('document.getElementById("call").click() || true');
  await customer.until(shows('Calling our team'));
  await customer.shot('2-customer-ringing.png');
  const awb = await customer.run('(await fetch(url)).json().then((d) => d.messages[0].text.match(/ending (\\w+)/)[1])');
  await desk.until(`S.ringing.some((r) => r.awb.endsWith('${awb}'))`);
  await desk.shot('3-desk-ringing.png');
  await desk.run(`answerCall(S.ringing.find((r) => r.awb.endsWith('${awb}'))) && true`);
  await Promise.all([customer.until('call && call.clock'), desk.until('S.call && S.call.live')]);
  await wait(1500);
  const [atDesk, atCustomer] = await Promise.all([louder(desk, 'S.call.audio'), louder(customer, 'call.audio')]);
  check('the desk hears the customer', atDesk > 0, atDesk.toFixed(4));
  check('the customer hears the desk', atCustomer > 0, atCustomer.toFixed(4));
  check('the chat is now with the desk', await desk.run('S.chat.chat.mine'));
  await Promise.all([customer.shot('4-customer-talking.png'), desk.shot('5-desk-talking.png')]);
  await desk.run(press('Mute'));
  await wait(500);
  const muted = await louder(customer, 'call.audio');
  check('Mute silences the desk', muted < atCustomer / 100, muted.toFixed(6));
  await desk.run(press('Unmute'));
  await wait(22_000);
  check('the call outlasts the 20 second check', await customer.run('Boolean(call && call.clock)'));
  await customer.run('document.getElementById("call-end").click() || true');
  await desk.until(shows('The customer hung up.'), 8);
  check('the customer hangs up and the desk is told', await desk.run('S.call === null'));

  await customer.until('document.getElementById("call")?.hidden === false');
  await customer.run('document.getElementById("call").click() || true');
  await desk.until(`S.ringing.some((r) => r.awb.endsWith('${awb}'))`);
  await desk.run(`answerCall(S.ringing.find((r) => r.awb.endsWith('${awb}'))) && true`);
  await Promise.all([customer.until('call && call.clock'), desk.until('S.call && S.call.live')]);
  await customer.run('send("stop messaging me") || true');
  await Promise.all([customer.until('call === null'), desk.until('S.call === null')]);
  check('a typed STOP ends the call at both ends', await desk.run(shows('The customer asked to stop')));
  await customer.until('document.getElementById("call").hidden');
  check('after a STOP the customer page has no call button', true);
  await Promise.all([customer.shot('6-customer-after-stop.png'), desk.shot('7-desk-after-stop.png')]);

  await missed.until(shows('No one could answer. Our team will reply here.'), 60 - (Date.now() - missedAt) / 1000);
  check('nobody answered the second customer, who is told so', true, `${Math.round((Date.now() - missedAt) / 1000)} s`);
  await missed.shot('8-customer-missed.png');
  const errors = [...customer.errors, ...missed.errors, ...desk.errors];
  check('no errors on the pages', errors.length === 0, errors.join('; '));
} catch (error) {
  check('the run finished', false, error.message);
} finally {
  await Promise.all(opened.map((close) => close()));
}
process.exit(bad ? 1 : 0);
