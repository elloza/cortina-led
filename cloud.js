// Web pública: en lugar de hablar con el PC, deja los encargos en Turso y la pasarela ESP32 los
// recoge. La dirección y la clave de la base de datos solo se guardan en este navegador.
(() => {
'use strict';

const STORE = 'cortina-led';
const N = 20;
const OFFLINE_AFTER = 120;  // segundos sin noticias de la pasarela

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS anim(id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', saved INTEGER NOT NULL DEFAULT 0,
     created INTEGER NOT NULL DEFAULT (unixepoch()), frames INTEGER NOT NULL, speed INTEGER NOT NULL, size INTEGER NOT NULL, crc INTEGER NOT NULL,
     turn INTEGER NOT NULL)`,  // turn: con qué orientación se empaquetó (1 controlador a la derecha, 2 del revés)
  'CREATE TABLE IF NOT EXISTS chunk(anim TEXT NOT NULL, n INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(anim, n))',
  // Una sola fila: lo último que se quiere ver. `message` es la orden Bluetooth en hexadecimal.
  `CREATE TABLE IF NOT EXISTS desired(id INTEGER PRIMARY KEY CHECK(id=1), rev INTEGER NOT NULL, anim TEXT,
     message TEXT NOT NULL, cmd INTEGER NOT NULL, wake INTEGER NOT NULL)`,
  // Una sola fila: el último parte de la pasarela.
  `CREATE TABLE IF NOT EXISTS device(id INTEGER PRIMARY KEY CHECK(id=1), seen INTEGER, firmware TEXT, uptime INTEGER,
     target INTEGER, applied INTEGER, phase TEXT, error TEXT, done INTEGER, total INTEGER, tries INTEGER,
     wifi INTEGER, rssi INTEGER, ago INTEGER, power INTEGER, mode INTEGER)`,
  'CREATE TABLE IF NOT EXISTS setting(name TEXT PRIMARY KEY, value TEXT)',
];

/* --- Órdenes Bluetooth sencillas (las mismas de cortina/protocol.py) --- */
const hex = bytes => Array.from(bytes, b => (b & 255).toString(16).padStart(2, '0')).join('');
const summed = bytes => [...bytes, bytes.reduce((a, b) => a + b, 0) & 255];
const orders = {
  power: on => ({ message: hex(summed([0x3B, on ? 0x23 : 0x24, 0, 0, 0, 0, 0, 0, 0, 0x32, 0, 0])), cmd: 11, wake: 0 }),
  play: (speed, brightness) => ({ message: hex([0xE2, 9, 1, speed, brightness, 0]), cmd: 10, wake: 1 }),
  effect: (number, speed, brightness) => ({ message: hex([0xE0, 2, 0, number, speed, brightness]), cmd: 10, wake: 1 }),
  color(text, brightness) {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(text.slice(i, i + 2), 16) / 255);
    const high = Math.max(r, g, b), span = high - Math.min(r, g, b);
    let hue = 0;
    if (span) hue = high === r ? (g - b) / span : high === g ? 2 + (b - r) / span : 4 + (r - g) / span;
    const packed = (Math.round((hue * 60 + 360) % 360) % 360) << 7 | Math.round(high ? span / high * 100 : 0);
    return { message: hex(summed([0x3B, 0xA1, packed >> 8, packed & 255, brightness, 0, 0, 0, 0, 0, 0, 0])), cmd: 11, wake: 1 };
  },
};

/* --- Animación empaquetada --- */
function crc32(bytes) {
  let crc = ~0;
  for (const byte of bytes) {
    crc ^= byte;
    for (let k = 0; k < 8; k++) crc = crc >>> 1 ^ (crc & 1 ? 0xEDB88320 : 0);
  }
  return ~crc >>> 0;
}
function unlz4(block, size) {
  const out = new Uint8Array(size);
  let from = 0, to = 0;
  const extended = value => {
    if (value === 15) { let more; do { more = block[from++]; value += more; } while (more === 255); }
    return value;
  };
  while (from < block.length) {
    const token = block[from++];
    for (let n = extended(token >> 4); n > 0; n--) out[to++] = block[from++];
    if (from >= block.length) break;
    const offset = block[from++] | block[from++] << 8;
    for (let n = extended(token & 15) + 4; n > 0; n--, to++) out[to] = out[to - offset];
  }
  return out;
}
function pixel(value) {
  const h = (value >> 9) / 20 % 6, s = (value >> 5 & 15) / 15, v = (value & 31) / 31;
  return [5, 3, 1].map(n => {
    const k = (n + h) % 6;
    return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))));
  });
}
// Para enseñar una guardada sin esperar a que cargue Python.
function unpack(pack, side, flip) {
  const word = at => pack[at] << 8 | pack[at + 1];
  const count = word(4), out = new Uint8Array(count * 1200);
  let at = 6 + 2 * count;
  for (let f = 0; f < count; f++) {
    const size = word(6 + 2 * f), frame = unlz4(pack.subarray(at, at + size), 800);
    at += size;
    for (let i = 0; i < N * N; i++) {
      const column = Math.floor(i / N), row = i % N;
      const x = side === 'right' ? N - 1 - column : column, y = flip ? N - 1 - row : row;
      out.set(pixel(frame[2 * i] << 8 | frame[2 * i + 1]), (f * N * N + y * N + x) * 3);
    }
  }
  return { count, frames: out };
}
const toBase64 = bytes => {
  let text = '';
  for (let i = 0; i < bytes.length; i += 8192) text += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(text);
};
const fromBase64 = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));

/* --- Turso --- */
function cleanUrl(text) {
  const url = text.trim().replace(/^(libsql|turso|wss):\/\//, 'https://').replace(/\/+$/, '');
  return url.includes('://') ? url : 'https://' + url;
}
const encode = value => value === null || value === undefined ? { type: 'null' }
  : typeof value === 'number' ? { type: 'integer', value: String(value) } : { type: 'text', value };
const decode = cell => cell.type === 'integer' ? Number(cell.value) : cell.type === 'null' ? null : cell.value;

async function sql(access, ...statements) {
  let response;
  try {
    response = await fetch(access.url + '/v2/pipeline', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(access.token && { Authorization: 'Bearer ' + access.token }) },
      body: JSON.stringify({ requests: [
        ...statements.map(([text, ...args]) => ({ type: 'execute', stmt: { sql: text, args: args.map(encode) } })),
        { type: 'close' },
      ] }),
    });
  } catch { throw new Error('No hay conexión con Turso. Revisa internet o la dirección de la base de datos.'); }
  if (response.status === 401 || response.status === 403) throw new Error('Turso no acepta la clave de acceso.');
  if (response.status === 404) throw new Error('No existe esa base de datos en Turso.');
  if (!response.ok) throw new Error(`Turso ha respondido con un error (${response.status}).`);
  const { results } = await response.json();
  const failed = results.find(result => result.type !== 'ok');
  if (failed) throw new Error('Turso: ' + failed.error.message);
  return results.slice(0, -1).map(result => result.response.result.rows.map(row => row.map(decode)));
}

/* --- Entrar con nombre y contraseña: abre acceso.json, que escribe acceso.py --- */
async function unlock(locked, name, password) {
  const secret = new TextEncoder().encode(name.trim().toLowerCase() + '\n' + password.trim());
  const base = await crypto.subtle.importKey('raw', secret, 'PBKDF2', false, ['deriveKey']);
  const key = await crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt: fromBase64(locked.salt), iterations: locked.rounds },
    base, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
  let open;
  try { open = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: fromBase64(locked.nonce) }, key, fromBase64(locked.data)); }
  catch { throw new Error('El nombre o la contraseña no son correctos.'); }
  const [url, token] = JSON.parse(new TextDecoder().decode(open));
  return { url: cleanUrl(url), token };
}

if (typeof module !== 'undefined') { module.exports = { orders, crc32, unpack, cleanUrl, unlock, SCHEMA }; return; }

/* --- Acceso --- */
let access = null, ui, settings = { controller_side: 'right', flip: false }, current = null, broken = '';
const read = () => { try { return JSON.parse(localStorage.getItem(STORE)); } catch { return null; } };
const db = (...statements) => sql(access, ...statements);

function readLink(hash) {
  const code = new URLSearchParams(hash).get('acceso');
  if (!code) return null;
  try {
    const [url, token] = JSON.parse(atob(code.replace(/-/g, '+').replace(/_/g, '/')));
    return { url: cleanUrl(url), token };
  } catch { return null; }
}
function accessFromLink() {
  const found = readLink(location.hash.slice(1));
  if (location.hash.includes('acceso=')) history.replaceState(null, '', location.pathname + location.search);  // que no quede a la vista
  return found;
}
const accessLink = () => location.origin + location.pathname + '#acceso=' +
  btoa(JSON.stringify([access.url, access.token])).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

/* --- Motor de dibujo --- */
let worker, calls = new Map(), serial = 0;
function startEngine() {
  worker = new Worker('worker.js?v=78d42ac2', { type: 'module' });
  const fail = text => {
    broken = 'No se ha podido cargar el motor de dibujo. Recarga la página.';
    console.error(text);
    for (const done of calls.values()) done({ error: broken });
    calls.clear();
  };
  worker.onerror = event => fail(event.message);
  worker.onmessage = ({ data }) => {
    if (data.broken) return fail(data.broken);
    const done = calls.get(data.id);
    if (done) { calls.delete(data.id); done(data.result); }
  };
}
async function draw(request) {
  if (broken) throw new Error(broken);
  const result = await new Promise(done => { calls.set(++serial, done); worker.postMessage({ id: serial, request }); });
  if (result.error) throw new Error(result.error);
  return result;
}
// El navegador entiende más formatos que Python (HEIC, AVIF…) y endereza las fotos del móvil.
let shrunk = { from: null, to: null };
async function browserImage(spec) {
  if (spec.kind !== 'image' || /^data:image\/gif/.test(spec.data)) return spec;
  if (shrunk.from !== spec.data) {
    let to = spec.data;
    try {
      const bitmap = await createImageBitmap(await (await fetch(spec.data)).blob());
      const scale = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      to = canvas.toDataURL('image/png');
    } catch { /* que lo intente Python con el original */ }
    shrunk = { from: spec.data, to };
  }
  return { ...spec, data: shrunk.to };
}

/* --- Encargos --- */
const turnNow = () => (settings.controller_side === 'right' ? 1 : 0) | (settings.flip ? 2 : 0);

async function store(spec, name) {
  const made = await draw({ spec: await browserImage(spec), ...settings, pack: true });
  return keep(fromBase64(made.pack), made.count, name ? ui.levels().speed : made.speed, name);
}
async function keep(pack, frames, speed, name) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', pack));
  const id = hex(digest.subarray(0, 8));
  const pieces = [];
  for (let i = 0; i < pack.length; i += 3000) pieces.push(toBase64(pack.subarray(i, i + 3000)));
  await db(['DELETE FROM chunk WHERE anim=?', id],
           ...pieces.map((data, n) => ['INSERT OR REPLACE INTO chunk(anim,n,data) VALUES(?,?,?)', id, n, data]));
  await db([`INSERT INTO anim(id,name,saved,frames,speed,size,crc,turn) VALUES(?,?,?,?,?,?,?,?)
             ON CONFLICT(id) DO UPDATE SET created=unixepoch(), saved=max(saved,excluded.saved),
             turn=excluded.turn, name=CASE WHEN excluded.saved THEN excluded.name ELSE name END,
             speed=CASE WHEN excluded.saved THEN excluded.speed ELSE speed END`,
            id, name || '', name ? 1 : 0, frames, speed, pack.length, crc32(pack), turnNow()]);
  return id;
}
async function load(id) {
  const [[row], chunks] = await db(['SELECT name,frames,speed,turn FROM anim WHERE id=?', id],
                                   ['SELECT data FROM chunk WHERE anim=? ORDER BY n', id]);
  if (!row) throw new Error('Esa animación ya no existe.');
  const parts = chunks.map(([data]) => fromBase64(data));
  const pack = new Uint8Array(parts.reduce((total, part) => total + part.length, 0));
  let at = 0;
  for (const part of parts) { pack.set(part, at); at += part.length; }
  return { name: row[0], frames: row[1], speed: row[2], turn: row[3], pack };
}
// Si la cortina se ha recalibrado desde que se guardó, la animación se gira antes de enviarla.
async function aligned(id) {
  const [[row]] = await db(['SELECT turn FROM anim WHERE id=?', id]);
  if (row && row[0] === turnNow()) return id;
  const old = await load(id), change = old.turn ^ turnNow();
  const { pack } = await draw({ pack: toBase64(old.pack), turn: [!!(change & 1), !!(change & 2)] });
  const fresh = await keep(fromBase64(pack), old.frames, old.speed, old.name);
  if (fresh !== id) await db(['UPDATE anim SET saved=0 WHERE id=?', id]);
  api.chosen = fresh;
  await listSaved();
  return fresh;
}
async function want(order, anim = null) {
  const [rows] = await db([`INSERT INTO desired(id,rev,anim,message,cmd,wake) VALUES(1,unixepoch(),?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET rev=max(desired.rev+1,excluded.rev),anim=excluded.anim,message=excluded.message,
    cmd=excluded.cmd,wake=excluded.wake RETURNING rev`, anim, order.message, order.cmd, order.wake]);
  current = { rev: rows[0][0], since: Date.now() };
}

/* --- Pasarela --- */
const FIELDS = ['phase', 'error', 'done', 'total', 'tries', 'target', 'applied', 'rssi', 'ago', 'power', 'wifi', 'firmware'];
async function device() {
  const [[row]] = await db([`SELECT unixepoch()-seen,${FIELDS.join(',')} FROM device WHERE id=1`]);
  if (!row) return null;
  const info = Object.fromEntries(FIELDS.map((name, i) => [name, row[i + 1]]));
  info.age = row[0];
  info.online = info.age < OFFLINE_AFTER;
  return info;
}
function since(seconds) {
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  return seconds < 172800 ? `${Math.round(seconds / 3600)} h` : `${Math.round(seconds / 86400)} días`;
}
function describe(info) {
  if (!info) return 'La pasarela no se ha conectado nunca';
  if (!info.online) return `Pasarela desconectada desde hace ${since(info.age)}`;
  let text = 'Pasarela conectada. ';
  if (info.phase === 'waiting' || info.ago < 0 || info.ago > 600) return text + 'No ve la cortina';
  text += info.power < 0 ? 'Cortina a la vista' : info.power ? 'Cortina encendida' : 'Cortina apagada';
  return text + (info.rssi < -85 ? ' (señal floja)' : '');
}
// Lo que enseña la cabecera.
function brief(info) {
  const seen = info && info.online && info.phase !== 'waiting' && info.ago >= 0 && info.ago <= 600;
  return { text: describe(info), level: seen ? 'ok' : info && info.online ? 'warn' : 'off',
           on: seen && info.power >= 0 ? !!info.power : null };
}
// Cómo va el último encargo, con la forma que espera index.html.
function progress(info) {
  if (!current) return { state: 'idle' };
  const waited = (Date.now() - current.since) / 1000;
  if (info && info.applied >= current.rev) {
    const failed = info.applied === current.rev && info.phase === 'failed';
    return failed ? { state: 'error', error: 'La cortina no lo ha aceptado: ' + info.error }
                  : { state: 'done', note: 'Hecho. La cortina lo repite sola.' };
  }
  if (!info || !info.online) {
    return { state: 'done', late: true, note: 'Queda pendiente: la pasarela está desconectada y lo hará en cuanto vuelva.' };
  }
  if (info.target !== current.rev) {
    if (waited > 60) return { state: 'done', late: true, note: 'Queda pendiente: la pasarela tarda en contestar.' };
    return { state: 'connecting', label: 'Avisando a la pasarela…' };
  }
  if (info.phase === 'waiting' && info.tries >= 2) {
    return { state: 'done', late: true, note: 'La pasarela no consigue hablar con la cortina. Seguirá intentándolo sola: comprueba que está enchufada y que la app del móvil está cerrada.' };
  }
  if (info.phase === 'downloading' || info.phase === 'uploading') {
    return { state: 'uploading', done: info.done, total: info.total || 1,
             label: info.phase === 'uploading' ? 'Subiendo a la cortina' : 'Descargando en la pasarela' };
  }
  return { state: 'connecting', label: 'Buscando la cortina…' };
}
const pause = ms => new Promise(done => setTimeout(done, ms));
async function perform(order) {
  await want(order);
  for (;;) {
    await pause(1200);
    const info = await device(), job = progress(info);
    if (job.state === 'error') throw new Error(job.error);
    if (job.late) throw new Error(job.note);
    if (job.state === 'done') return brief(info);
  }
}

/* --- Lo que index.html pide a "su servidor" --- */
const routes = {
  catalog: async () => window.cortinaCatalog,
  async settings(body) {
    if (body) {
      settings = { controller_side: body.controller_side, flip: body.flip };
      await db(['INSERT OR REPLACE INTO setting(name,value) VALUES(?,?)', 'curtain', JSON.stringify(settings)]);
    } else {
      const [[row]] = await db(["SELECT value FROM setting WHERE name='curtain'"]);
      if (row) settings = JSON.parse(row[0]);
    }
    return { ...settings };
  },
  async preview({ spec }) {
    if (spec.kind !== 'saved') return draw({ spec: await browserImage(spec) });
    const { pack, speed, turn } = await load(spec.id);
    const { count, frames } = unpack(pack, turn & 1 ? 'right' : 'left', !!(turn & 2));
    return { count, frames: toBase64(frames), speed, note: '', kept: true };
  },
  async send({ spec, speed, brightness }) {
    const id = await (spec.kind === 'saved' ? aligned(spec.id) : store(spec));
    await want(orders.play(speed, brightness), id);
    // Limpieza de lo enviado hace días sin guardar. Si falla, ya se hará.
    const old = "SELECT id FROM anim WHERE saved=0 AND created<unixepoch()-172800 AND id NOT IN (SELECT anim FROM desired WHERE anim IS NOT NULL)";
    db([`DELETE FROM chunk WHERE anim IN (${old})`], [`DELETE FROM anim WHERE id IN (${old})`]).catch(() => {});
    return {};
  },
  async status() {
    if (current) await pause(800);
    const info = await device(), job = progress(info);
    return { job, state: brief(info) };
  },
  state: async () => brief(await device()),
  power: ({ on }) => perform(orders.power(on)),
  play: ({ speed, brightness }) => perform(orders.play(speed, brightness)),
  color: ({ color, brightness }) => perform(orders.color(color, brightness)),
  effect: ({ effect, speed, brightness }) => perform(orders.effect(effect, speed, brightness)),
};

/* --- Pantallas propias --- */
function element(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}
async function connect(candidate) {
  await sql(candidate, ...SCHEMA.map(text => [text]));
  access = candidate;
  localStorage.setItem(STORE, JSON.stringify(access));
}
async function lockedAccess() {
  try {
    const response = await fetch('acceso.json', { cache: 'no-cache' });
    return response.ok ? await response.json() : null;
  } catch { return null; }
}
async function askAccess(error) {
  const { $ } = ui;
  document.body.classList.add('asking');
  const locked = await lockedAccess();
  const plain = { required: true, autocapitalize: 'off', spellcheck: false };
  const note = element('p', { className: error ? 'bad' : 'hint', textContent: error || '' });
  note.setAttribute('role', 'status');
  const build = (title, hint, fields, action, find, other) => {
    const button = element('button', { className: 'main', textContent: action });
    const form = element('form', {}, element('section', {}, element('strong', { textContent: title }),
      element('p', { className: 'hint', textContent: hint }), ...fields, button, note, ...(other ? [other] : [])));
    form.onsubmit = async event => {
      event.preventDefault();
      button.disabled = true; note.className = 'hint'; note.textContent = 'Conectando…';
      try { await connect(await find()); location.reload(); }
      catch (problem) { note.className = 'bad'; note.textContent = problem.message; button.disabled = false; }
    };
    $('setup').replaceChildren(form);
  };
  const swap = (text, show) => {
    const button = element('button', { type: 'button', textContent: text });
    button.onclick = () => { note.textContent = ''; show(); };
    return button;
  };
  const byName = () => {
    const name = element('input', { ...plain, type: 'text', name: 'username', autocomplete: 'username' });
    const password = element('input', { ...plain, type: 'password', name: 'password', autocomplete: 'current-password' });
    build('Entra en tu cortina', 'Solo una vez en cada aparato.',
      [element('label', {}, 'Nombre', name), element('label', {}, 'Contraseña', password)],
      'Entrar', () => unlock(locked, name.value, password.value), swap('Entrar con un enlace o con Turso', byLink));
  };
  const byLink = () => {
    const url = element('input', { ...plain, type: 'text', placeholder: 'libsql://…turso.io', autocomplete: 'off' });
    const token = element('input', { type: 'password', required: true, autocomplete: 'off' });
    const secret = element('label', {}, 'Clave de acceso (token)', token);
    const pasted = () => readLink(url.value.trim().split('#')[1] || '');
    url.oninput = () => { secret.hidden = !!pasted(); token.required = !pasted(); };
    build('Conecta con tu cortina',
      'Solo una vez en cada aparato. Si ya la usas en otro, pega su enlace de acceso; si no, la dirección y la clave de Turso.',
      [element('label', {}, 'Enlace de acceso o dirección de Turso', url), secret],
      'Conectar', () => pasted() || { url: cleanUrl(url.value), token: token.value.trim() },
      locked && swap('Entrar con nombre y contraseña', byName));
  };
  (locked ? byName : byLink)();
  $('setup').hidden = false;
}
// Miniaturas de las guardadas. El id es la huella del contenido: una vez hechas, valen siempre.
const THUMBS = STORE + '-miniaturas';
let thumbs = {};
try { thumbs = JSON.parse(localStorage.getItem(THUMBS)) || {}; } catch { /* se vuelven a hacer */ }
async function thumbnail(id) {
  if (!thumbs[id]) {
    const { pack, turn } = await load(id);
    const { count, frames } = unpack(pack, turn & 1 ? 'right' : 'left', !!(turn & 2));
    let best = 0, most = -1;
    for (let f = 0; f < count; f++) {
      const light = frames.subarray(f * 1200, (f + 1) * 1200).reduce((a, b) => a + b, 0);
      if (light > most) { most = light; best = f; }
    }
    thumbs[id] = toBase64(frames.subarray(best * 1200, (best + 1) * 1200));
  }
  return fromBase64(thumbs[id]);
}
async function addThumbnails(cards) {
  try {
    for (const [id, node] of cards) node.querySelector('canvas').replaceWith(ui.card('', await thumbnail(id)).firstChild);
    localStorage.setItem(THUMBS, JSON.stringify(Object.fromEntries(cards.map(([id]) => [id, thumbs[id]]))));
  } catch { /* sin miniatura también se puede elegir */ }
}
async function listSaved() {
  const { $ } = ui;
  const [rows] = await db(['SELECT id,name FROM anim WHERE saved=1 ORDER BY name COLLATE NOCASE']);
  $('savedHint').textContent = rows.length ? '' : 'Aún no hay ninguna. Prepara algo en otra sección y guárdalo.';
  $('savedHint').hidden = !!rows.length;
  const cards = rows.map(([id, name]) => {
    const pick = ui.card(name, null, () => {
      choose(id, name);
      for (const [, other] of cards) other.classList.toggle('on', other === pick);
      ui.refresh();
    });
    pick.classList.add('pick');
    pick.classList.toggle('on', id === api.chosen);
    return [id, pick];
  });
  $('saved').replaceChildren(...cards.map(([, node]) => node));
  addThumbnails(cards);
}
function choose(id, name) {
  api.chosen = id;
  ui.$('dropText').textContent = `¿Borrar «${name}»?`;
}
async function dropChosen() {
  ui.close('drop');
  try {
    await db(['UPDATE anim SET saved=0 WHERE id=?', api.chosen]);  // la limpieza la quita más tarde
    api.chosen = null;
    await listSaved();
    ui.refresh();
  } catch (error) { ui.say(error.message, true); }
}
function addAccessButtons() {
  const { $, say } = ui;
  const phone = navigator.share && matchMedia('(pointer: coarse)').matches;
  const share = element('button', { textContent: phone ? 'Compartir acceso' : 'Copiar enlace de acceso' });
  share.onclick = async () => {
    if (phone) { navigator.share({ title: 'Cortina LED', url: accessLink() }).catch(() => {}); return; }
    ui.close('settings');
    try { await navigator.clipboard.writeText(accessLink()); say('Enlace copiado. Quien lo tenga podrá manejar la cortina.'); }
    catch { say('El navegador no deja copiar el enlace.', true); }
  };
  const forget = element('button', { textContent: 'Olvidar aquí', title: 'Borra la clave de este dispositivo' });
  forget.onclick = () => { localStorage.removeItem(STORE); location.reload(); };
  $('side').closest('section').append(
    element('p', { className: 'hint', textContent: 'Para usarla desde otro móvil, abre allí el enlace de acceso. Quien lo tenga podrá manejar la cortina.' }),
    element('div', { className: 'line' }, share, forget));
}

const api = window.cortinaCloud = {
  chosen: null,
  api: (path, body) => routes[path](body),
  async start(hooks) {
    ui = hooks;
    const { $, say } = ui;
    const linked = accessFromLink();
    access = read();
    try {
      if (linked) await connect(linked);
      else if (access) await db(['SELECT 1 FROM desired'], ['SELECT 1 FROM setting']).catch(error => {
        if (/no such table/.test(error.message)) return connect(access);
        throw error;
      });
      else return askAccess();
    } catch (error) {
      // Sin internet no hay que volver a pedir la clave; con la clave mal, sí.
      if (!access || /clave|No existe/.test(error.message)) return askAccess(error.message);
      say(error.message, true);
    }
    startEngine();
    document.querySelector('[data-tab=saved]').hidden = false;
    addAccessButtons();
    $('dropYes').onclick = dropChosen;
    $('keepForm').onsubmit = async event => {
      event.preventDefault();
      if (ui.isBusy()) return;
      ui.close('keep'); ui.setBusy(true); say('Guardando…');
      try {
        const name = $('keepName').value.trim();
        await store(ui.spec(), name);
        await listSaved();
        $('keepName').value = '';
        say(`«${name}» está en Guardadas.`);
      } catch (error) { say(error.message, true); }
      ui.setBusy(false);
    };
    say('Preparando el motor de dibujo…');
    await ui.boot();
    listSaved().catch(error => say(error.message, true));
    setInterval(async () => {
      if (document.hidden || ui.isBusy()) return;
      try { const info = await device(); if (!ui.isBusy()) ui.showState(brief(info)); }
      catch { ui.showState({ text: 'Sin conexión a internet', level: 'off' }); }
    }, 6000);
  },
};
})();
