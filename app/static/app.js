'use strict';

const $ = (sel) => document.querySelector(sel);

const els = {
  header: $('.top'),
  form: $('#scan-form'),
  url: $('#url'),
  scanBtn: $('#scan-btn'),
  status: $('#status'),
  statusText: $('#status-text'),
  linkHint: $('#link-hint'),
  failedLinks: $('#failed-links'),
  spinner: $('#spinner'),
  stopScan: $('#stop-scan'),
  passwordForm: $('#password-form'),
  password: $('#password'),
  unlock: $('#unlock'),
  empty: $('#empty'),
  result: $('#result'),
  profile: $('#profile'),
  pAvatar: $('#p-avatar'),
  pUser: $('#p-user'),
  pName: $('#p-name'),
  toolbar: $('.toolbar'),
  kinds: $('#kinds'),
  selectAll: $('#select-all'),
  summary: $('#summary'),
  dest: $('#dest'),
  download: $('#download'),
  hint: $('#hint'),
  grid: $('#grid'),
  picker: $('#picker'),
  pickerTitle: $('#picker-title'),
  pickerAll: $('#picker-all'),
  pickerCount: $('#picker-count'),
  pickerDone: $('#picker-done'),
  pickerGrid: $('#picker-grid'),
  job: $('#job'),
  jobTitle: $('#job-title'),
  jobDetail: $('#job-detail'),
  jobBar: $('#job-bar'),
  jobCurrent: $('#job-current'),
  jobFiles: $('#job-files'),
  crumbs: $('#crumbs'),
  subfoldersText: $('#subfolders-text'),
  banner: $('#banner'),
  bannerText: $('#banner-text'),
  bannerGet: $('#banner-get'),
  bannerClose: $('#banner-close'),
  jobErrors: $('#job-errors'),
  jobCancel: $('#job-cancel'),
  jobOpen: $('#job-open'),
  jobClose: $('#job-close'),
  openSettings: $('#open-settings'),
  openUpdates: $('#open-updates'),
  updatesDot: $('#updates-dot'),
  updates: $('#updates'),
  updatesList: $('#updates-list'),
  updatesCheck: $('#updates-check'),
  updatesClose: $('#updates-close'),
  updatesRestart: $('#updates-restart'),
  restartNow: $('#restart-now'),
  quitApp: $('#quit-app'),
  settings: $('#settings'),
  settingsList: $('#settings-list'),
  settingsClose: $('#settings-close'),
  platform: $('#platform'),
  subfolders: $('#subfolders'),
  caption: $('#caption'),
  chooseDest: $('#choose-dest'),
  section: $('#section'),
};

// The Android app adds window.Native; touch screens get tap and hold
// instead of double-click and Shift.
const native = window.Native || null;
const touch = window.matchMedia('(pointer: coarse)').matches;

const state = {
  android: false,
  appUpdate: null,
  scanId: null,
  version: -1,
  data: null,
  postById: new Map(),
  mediaByKey: new Map(),
  sizes: new Map(),         // media key -> bytes, or null when the server can't tell
  mode: 'posts',            // 'posts' grid, 'photos' (one post's items) or 'tree'
  selected: new Set(),      // post ids; media keys in 'photos' and 'tree' mode
  folder: null,             // 'tree' mode: id of the folder being looked at
  children: new Map(),      // 'tree' mode: folder id -> folders in it
  under: new Map(),         // 'tree' mode: folder id -> every file in it, at any depth
  photoPick: new Map(),     // post id -> Set of chosen photo keys (absent = all)
  defaultsApplied: false,
  kinds: { video: true, image: true, audio: true, avatar: true },
  cards: new Map(),
  pollTimer: null,
  jobId: null,
  jobRunning: false,
  jobStarting: false,
};

const HINTS = {
  posts: 'Click = select/unselect · Shift+click = select range · Ctrl+A = all · ' +
         'Double-click a multi-item post to pick its items',
  photos: 'Click an item to check/uncheck · Shift+click = range · Ctrl+A = all',
  tree: 'Click = select/unselect (a folder selects everything in it) · Shift+click = range · ' +
        'Ctrl+A = all here · Open a folder with “Open” or a double-click · Backspace = up',
};
if (touch) {
  HINTS.posts = 'Tap = select/unselect · Press and hold = select a range · Tap the “photos” badge to pick items';
  HINTS.photos = 'Tap to check/uncheck · Press and hold = range';
  HINTS.tree = 'Tap a folder to open it, its box to select it · Press and hold = range · Back = up';
}

// ---------------------------------------------------------------- helpers

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) if (child != null) el.append(child);
  return el;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function fmtDate(ts) {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleDateString('en-GB',
    { day: 'numeric', month: 'short', year: 'numeric' });
}

function fmtDuration(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

function fmtBytes(bytes) {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(2)} GB`;
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(1)} MB`;
  return `${Math.round(bytes / 1e3)} KB`;
}

function storage(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* private window etc. */ }
  return null;
}

/* Spinner + disabled while a process runs; the label returns when done. */
function markBusy(button, on, label) {
  if (on) {
    if (!button.dataset.label) button.dataset.label = button.textContent;
    button.textContent = label || button.dataset.label;
    button.classList.add('busy');
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
  } else if (button.dataset.label) {
    button.textContent = button.dataset.label;
    delete button.dataset.label;
    button.classList.remove('busy');
    button.disabled = false;
    button.removeAttribute('aria-busy');
  }
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

const dims = (m) => (m.w && m.h ? `${m.w}×${m.h}` : '');

function sizeOf(media) {
  if (media.size) return media.size;
  return state.sizes.has(media.key) ? state.sizes.get(media.key) : undefined;
}

/* "4.2 MB", "≥ 4.2 MB" when some sizes are unknown, "…" while loading. */
function sizeText(list) {
  if (!list.length) return '';
  let total = 0;
  let pending = 0;
  let unknown = 0;
  for (const m of list) {
    const size = sizeOf(m);
    if (size === undefined) pending++;
    else if (size === null) unknown++;
    else total += size;
  }
  if (!total) return pending ? '…' : '';
  return (pending || unknown ? '≥ ' : '') + fmtBytes(total);
}

const imagesOf = (post) => post.media.filter((m) => m.kind === 'image');
// Photos and videos of a post; carousels (TikTok photos, X, Instagram) let
// you pick among them individually.
const itemsOf = (post) => post.media.filter((m) => m.kind !== 'audio' && m.kind !== 'avatar');
const pickable = (post) => itemsOf(post).length > 1 || imagesOf(post).length > 0;

function itemsLabel(list) {
  const videos = list.filter((m) => m.kind === 'video').length;
  const photos = list.filter((m) => m.kind === 'image').length;
  const other = list.length - videos - photos;
  return [videos && plural(videos, 'video'), photos && plural(photos, 'photo'),
    other && plural(other, 'file')].filter(Boolean).join(' + ');
}

function isPicked(post, media) {
  const picked = state.photoPick.get(post.id);
  return !picked || picked.has(media.key);
}

function wanted(kind) {
  return kind === 'other' || !!state.kinds[kind];
}

// ---------------------------------------------------------------- selection

/* Selection over the cards in `container`: a click selects or unselects
   that card, Shift+click adds the range from the last clicked card. */
function bindSelection(container, { ids, set, onChange, onOpen, tap }) {
  let anchor = null;

  const choose = (id, range) => {
    const selected = set();
    const order = ids();
    if (range && anchor !== null && order.includes(anchor)) {
      let a = order.indexOf(anchor);
      let b = order.indexOf(id);
      if (a > b) [a, b] = [b, a];
      for (const x of order.slice(a, b + 1)) selected.add(x);
    } else {
      if (selected.has(id)) selected.delete(id); else selected.add(id);
      anchor = id;
    }
    onChange();
  };

  // Press and hold on a touch screen arrives as a context menu.
  container.addEventListener('contextmenu', (e) => {
    const card = e.target.closest('.card');
    if (!touch || !card) return;
    e.preventDefault();
    choose(card.dataset.id, true);
  });

  container.addEventListener('mousedown', (e) => {
    if (e.shiftKey) e.preventDefault();   // no text selection on shift-click
  });

  container.addEventListener('click', (e) => {
    if (e.target.closest('a, button')) return;
    const card = e.target.closest('.card');
    if (!card) return;
    if (tap && tap(card.dataset.id, e)) return;
    choose(card.dataset.id, e.shiftKey);
  });

  container.addEventListener('dblclick', (e) => {
    const card = e.target.closest('.card');
    if (card && onOpen && !e.target.closest('a, button, .check')) onOpen(card.dataset.id);
  });

  return {
    reset() { anchor = null; },
    selectAll() {
      const selected = set();
      for (const id of ids()) selected.add(id);
      onChange();
    },
  };
}

/* In 'tree' mode the selection holds files; a folder card stands for every
   file inside it. */
const keysOf = (id) => (state.under.has(id) ? state.under.get(id).map((m) => m.key) : [id]);
const treeSet = {
  has(id) {
    const keys = keysOf(id);
    return keys.length > 0 && keys.every((k) => state.selected.has(k));
  },
  add(id) { keysOf(id).forEach((k) => state.selected.add(k)); },
  delete(id) { keysOf(id).forEach((k) => state.selected.delete(k)); },
};

const mainSelection = bindSelection(els.grid, {
  ids: () => currentItems().map((item) => item.id),
  set: () => (state.mode === 'tree' ? treeSet : state.selected),
  onChange: paint,
  // On a phone, tapping a folder opens it (its checkbox selects it).
  tap(id, e) {
    if (!touch || state.mode !== 'tree' || !state.under.has(id)) return false;
    if (e.target.closest('.check')) return false;
    openFolder(id);
    return true;
  },
  onOpen(id) {
    if (state.mode === 'tree') {
      if (state.under.has(id)) openFolder(id);
      return;
    }
    const post = state.postById.get(id);
    if (!post) return;
    if (pickable(post)) openPicker(id);
    else if (post.url) window.open(post.url, '_blank', 'noreferrer');
  },
});

document.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'a') return;
  if (e.target.closest('input, textarea')) return;
  if (els.picker.open) {
    e.preventDefault();
    pickerSelection.selectAll();
  } else if (!els.result.hidden) {
    e.preventDefault();
    mainSelection.selectAll();
  }
});

els.selectAll.addEventListener('change', () => {
  if (els.selectAll.checked) { mainSelection.selectAll(); return; }
  if (state.mode === 'tree') currentItems().forEach((item) => treeSet.delete(item.id));
  else state.selected.clear();
  paint();
});

// ---------------------------------------------------------------- folders

function indexTree(posts) {
  state.children = new Map();
  for (const post of posts) {
    const parent = post.parent || '';
    if (!state.children.has(parent)) state.children.set(parent, []);
    state.children.get(parent).push(post);
  }
  for (const list of state.children.values()) {
    list.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  }
  state.under = new Map();
  const collect = (post) => {
    const files = [...post.media];
    for (const child of state.children.get(post.id) || []) files.push(...collect(child));
    state.under.set(post.id, files);
    return files;
  };
  (state.children.get('') || []).forEach(collect);
}

const folderName = (post) => (!post.parent && post.name.toLowerCase() === 'root'
  ? 'Gofile share' : post.name);

function openFolder(id) {
  state.folder = id;
  state.cards.clear();
  els.grid.replaceChildren();
  mainSelection.reset();
  renderCrumbs();
  renderGrid();
  paint();
  const top = els.result.getBoundingClientRect().top + window.scrollY - els.header.offsetHeight;
  if (window.scrollY > top) window.scrollTo(0, top);
}

function renderCrumbs() {
  els.crumbs.hidden = state.mode !== 'tree';
  if (state.mode !== 'tree') return;
  const chain = [];
  for (let post = state.postById.get(state.folder); post; post = state.postById.get(post.parent)) {
    chain.unshift(post);
  }
  const parts = [];
  if (chain.length > 1) {
    const up = h('button', { type: 'button', class: 'up', text: '‹ Back' });
    up.addEventListener('click', () => openFolder(chain[chain.length - 2].id));
    parts.push(up);
  }
  chain.forEach((post, i) => {
    if (i) parts.push(h('span', { class: 'muted', text: '›' }));
    if (i === chain.length - 1) {
      parts.push(h('b', { text: folderName(post) }));
    } else {
      const link = h('button', { type: 'button', class: 'link', text: folderName(post) });
      link.addEventListener('click', () => openFolder(post.id));
      parts.push(link);
    }
  });
  els.crumbs.replaceChildren(...parts);
}

document.addEventListener('keydown', (e) => {
  if (e.key !== 'Backspace' || state.mode !== 'tree') return;
  if (e.target.closest('input, textarea, select') || document.querySelector('dialog[open]')) return;
  const parent = state.postById.get(state.folder)?.parent;
  if (parent) { e.preventDefault(); openFolder(parent); }
});

// ---------------------------------------------------------------- scanning

const PLACEHOLDERS = {
  auto: 'Paste a profile or post link (TikTok, X, Instagram, Imgur, …)',
  tiktok: 'TikTok username (e.g. @username) or a TikTok link',
  twitter: 'X username (e.g. @username) or an X post link',
  instagram: 'Instagram username or an Instagram post link',
  imgur: 'Imgur username or an Imgur link',
};

const SHORT_PLACEHOLDERS = {
  auto: 'Paste a link',
  tiktok: 'Username or TikTok link',
  twitter: 'Username or X link',
  instagram: 'Username or Instagram link',
  imgur: 'Username or Imgur link',
};

function updatePlaceholder() {
  const texts = window.matchMedia('(max-width: 640px)').matches ? SHORT_PLACEHOLDERS : PLACEHOLDERS;
  els.url.placeholder = texts[els.platform.value] || texts.auto;
  els.section.hidden = els.platform.value !== 'instagram';
}

els.section.addEventListener('change', () => storage('section', els.section.value));

/* The link box grows with what's pasted, and says how many links it holds. */
const LINK = /(?:https?:\/\/|www\.)[^\s<>"'\u3000]+/gi;

function countLinks(text) {
  const found = new Set((text.match(LINK) || []).map((l) => l.replace(/[.,;:!?)\]}>]+$/, '')));
  return found.size;
}

function fitUrl() {
  els.url.style.height = 'auto';
  els.url.style.height = `${Math.min(els.url.scrollHeight, 180)}px`;
  const links = countLinks(els.url.value);
  els.linkHint.hidden = links < 2;
  if (links >= 2) {
    els.linkHint.textContent =
      `${links} links found: they're read together into one list` +
      (els.platform.value === 'auto' ? '.' : ' (the platform choice is ignored).');
  }
}

els.url.addEventListener('input', fitUrl);
els.url.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    els.form.requestSubmit();
  }
});

els.platform.addEventListener('change', () => {
  storage('platform', els.platform.value);
  updatePlaceholder();
  els.url.focus();
});

els.form.addEventListener('submit', (e) => {
  e.preventDefault();
  els.password.value = '';
  startScan();
});

// A locked folder (Gofile) is scanned again with its password; the password
// only travels with that scan and isn't stored.
els.passwordForm.addEventListener('submit', (e) => {
  e.preventDefault();
  if (!els.password.value) return;
  markBusy(els.unlock, true, 'Unlocking…');
  startScan(els.password.value);
});

async function startScan(password) {
  const url = els.url.value.trim();
  if (!url) return;
  if (state.scanId && state.data?.status === 'running') {
    api(`/api/scan/${state.scanId}/cancel`, {}).catch(() => {});
  }
  resetResult();
  setStatus('Starting…', 'running');
  try {
    const { id } = await api('/api/scan', {
      url, platform: els.platform.value, section: els.section.value,
      password: password || undefined,
    });
    state.scanId = id;
    poll();
  } catch (err) {
    setStatus(err.message, 'error');
  }
}

els.stopScan.addEventListener('click', () => {
  if (!state.scanId) return;
  markBusy(els.stopScan, true, 'Stopping…');
  api(`/api/scan/${state.scanId}/cancel`, {}).catch(() => markBusy(els.stopScan, false));
});

function resetResult() {
  clearTimeout(state.pollTimer);
  Object.assign(state, {
    scanId: null, version: -1, data: null, mode: 'posts', defaultsApplied: false, folder: null,
  });
  state.children.clear();
  state.under.clear();
  els.crumbs.hidden = true;
  els.failedLinks.hidden = true;
  state.postById.clear();
  state.mediaByKey.clear();
  state.sizes.clear();
  sizeQueue.clear();
  state.selected.clear();
  state.photoPick.clear();
  state.cards.clear();
  mainSelection.reset();
  els.grid.replaceChildren();
  els.result.hidden = true;
  els.empty.hidden = true;
}

async function poll() {
  const id = state.scanId;
  if (!id) return;
  try {
    const data = await api(`/api/scan/${id}?v=${state.version}`);
    if (id !== state.scanId) return;
    if (!data.unchanged) {
      state.version = data.version;
      applyScan(data);
    }
    const error = data.error ?? state.data?.error;
    setStatus(data.status === 'error' ? error : data.message, data.status);
    const locked = data.status === 'error' && (data.needs_password ?? state.data?.needs_password);
    if (data.status !== 'running') markBusy(els.unlock, false);
    els.passwordForm.hidden = !locked;
    if (locked) {
      els.password.select();
      els.password.focus();
    }
    if (data.status === 'running') state.pollTimer = setTimeout(poll, 800);
  } catch (err) {
    setStatus(err.message, 'error');
  }
}

function setStatus(text, status) {
  els.status.hidden = !text;
  els.statusText.textContent = text || '';
  const running = status === 'running';
  els.spinner.hidden = !running;
  els.stopScan.hidden = !running;
  markBusy(els.scanBtn, running, 'Scanning…');
  if (!running) markBusy(els.stopScan, false);
  els.status.classList.toggle('error', status === 'error');
  layout();
}

function renderFailedLinks(data) {
  const failed = data.failed_links || [];
  els.failedLinks.hidden = !failed.length;
  if (!failed.length) return;
  els.failedLinks.querySelector('summary').textContent =
    `${plural(failed.length, 'link')} couldn't be read`;
  els.failedLinks.querySelector('ul').replaceChildren(...failed.map((item) =>
    h('li', {}, h('b', { text: item.url }), ` — ${item.error}`)));
}

function applyScan(data) {
  state.data = data;
  renderFailedLinks(data);
  state.postById = new Map(data.posts.map((p) => [p.id, p]));
  state.mediaByKey = new Map(data.posts.flatMap((p) => p.media.map((m) => [m.key, m])));
  if (data.avatar) {
    state.mediaByKey.set(data.avatar.key, data.avatar);
    if (sizeOf(data.avatar) === undefined && !sizeQueue.has(data.avatar.key)) {
      sizeQueue.add(data.avatar.key);
      sizeTimer ||= setTimeout(loadSizes, 250);
    }
  }
  if (!data.posts.length && !data.avatar) return;

  const done = data.status !== 'running';
  const tree = !!data.tree && data.posts.length > 0;
  const single = done && !data.profile && data.posts.length === 1 ? data.posts[0] : null;
  const mode = tree ? 'tree' : single && pickable(single) ? 'photos' : 'posts';
  if (tree) {
    indexTree(data.posts);
    if (!state.postById.has(state.folder)) state.folder = state.children.get('')?.[0]?.id;
  }
  if (mode !== state.mode) {
    state.mode = mode;
    state.selected.clear();
    state.cards.clear();
    els.grid.replaceChildren();
    mainSelection.reset();
  }
  // Links the user pasted are what they want: start with everything chosen.
  if (data.bulk && done && !state.defaultsApplied && mode === 'posts') {
    state.defaultsApplied = true;
    data.posts.forEach((post) => state.selected.add(post.id));
  }
  // A single post is what the user asked for, so start with all of it chosen.
  if (single && !state.defaultsApplied) {
    state.defaultsApplied = true;
    if (mode !== 'posts') single.media.filter((m) => m.kind !== 'audio' || mode === 'tree')
      .forEach((m) => state.selected.add(m.key));
    else state.selected.add(single.id);
  }

  els.empty.hidden = true;
  els.result.hidden = false;
  els.hint.textContent = HINTS[state.mode];
  // File shares keep their own names and folders, so these differ there.
  els.caption.closest('label').hidden = mode === 'tree';
  els.subfoldersText.textContent = mode === 'tree' ? 'Inside a “gofile” folder' : 'Subfolder per account';
  renderCrumbs();
  renderProfile(data);
  renderKinds(data);
  renderGrid();
  paint();
}

// ---------------------------------------------------------------- rendering

function renderProfile(data) {
  const profile = data.profile;
  els.profile.hidden = !profile;
  if (!profile) return;
  if (data.avatar?.thumb && els.pAvatar.getAttribute('src') !== data.avatar.thumb) {
    els.pAvatar.src = data.avatar.thumb;
  }
  els.pUser.textContent = '@' + profile.user;
  els.pUser.href = profile.url;
  const count = profile.expected
    ? `${data.posts.length} of ${profile.expected} posts`
    : `${data.posts.length} posts`;
  els.pName.textContent = [profile.name, count].filter(Boolean).join(' · ');
}

function renderKinds(data) {
  const media = data.posts.flatMap((p) => p.media);
  const counts = {
    video: media.filter((m) => m.kind === 'video').length,
    image: media.filter((m) => m.kind === 'image').length,
    audio: media.filter((m) => m.kind === 'audio').length,
    avatar: data.avatar ? 1 : 0,
  };
  for (const label of els.kinds.querySelectorAll('label')) {
    const kind = label.dataset.kind;
    label.hidden = !counts[kind];
    const n = label.querySelector('.n');
    if (n) n.textContent = counts[kind] ? `(${counts[kind]})` : '';
  }
}

els.kinds.addEventListener('change', (e) => {
  const label = e.target.closest('label');
  if (!label) return;
  state.kinds[label.dataset.kind] = e.target.checked;
  paint();
});

function currentItems() {
  const data = state.data;
  if (!data) return [];
  if (state.mode === 'photos') {
    return itemsOf(data.posts[0]).map((m) => ({ ...m, id: m.key }));
  }
  if (state.mode === 'tree') {
    const here = state.postById.get(state.folder);
    return [
      ...(state.children.get(state.folder) || []).map((post) => ({ id: post.id, folder: post })),
      ...(here?.media || []).map((m) => ({ ...m, id: m.key })),
    ];
  }
  return data.posts;
}

function renderGrid() {
  const items = currentItems();
  const keep = new Set(items.map((item) => item.id));
  for (const [id, card] of state.cards) {
    if (!keep.has(id)) {
      card.remove();
      state.cards.delete(id);
    }
  }
  const fragment = document.createDocumentFragment();
  for (const item of items) {
    let card = state.cards.get(item.id);
    const file = state.mode === 'photos' || (state.mode === 'tree' && !item.folder);
    const sig = item.folder ? 'folder' : file ? 'file' : String(item.media.length);
    if (!card || card.dataset.sig !== sig) {
      card = item.folder ? folderCard(item.folder) : file ? photoCard(item) : postCard(item);
      card.dataset.sig = sig;
      state.cards.get(item.id)?.remove();
      state.cards.set(item.id, card);
      if (!item.folder) sizeObserver.observe(card);
    }
    fragment.append(card);
  }
  els.grid.append(fragment);
}

function thumbImage(src) {
  const placeholder = () => h('div', { class: 'ph', text: 'no preview' });
  if (!src) return placeholder();
  const img = h('img', { src, loading: 'lazy', alt: '' });
  img.addEventListener('error', () => img.replaceWith(placeholder()), { once: true });
  return img;
}

function postCard(post) {
  const video = post.media.find((m) => m.kind === 'video');
  let badge = null;
  if (pickable(post)) {
    badge = h('button', { class: 'badge pick', type: 'button', title: 'Pick which items to keep' });
    badge.addEventListener('click', () => openPicker(post.id));
  } else if (video) {
    badge = h('span', { class: 'badge', text: post.duration ? `▶ ${fmtDuration(post.duration)}` : '▶ Video' });
  } else if (post.media.length > 1) {
    badge = h('span', { class: 'badge', text: `${post.media.length} files` });
  }

  return h('div', { class: 'card', dataset: { id: post.id } },
    h('div', { class: 'thumb' },
      thumbImage(post.thumb),
      h('div', { class: 'check', role: 'checkbox', title: 'Select' }),
      badge,
      post.url ? h('a', {
        class: 'open', href: post.url, target: '_blank', rel: 'noreferrer',
        title: 'Open original post', text: '↗',
      }) : null),
    h('div', { class: 'meta' },
      h('div', { class: 'date', text: fmtDate(post.ts) }),
      h('div', { class: 'info' }),
      h('p', { class: 'desc', text: post.desc || '—', title: post.desc || '' })));
}

function folderCard(post) {
  const open = h('button', { class: 'badge open-folder', type: 'button', text: 'Open ›' });
  open.addEventListener('click', () => openFolder(post.id));
  return h('div', { class: 'card folder', dataset: { id: post.id } },
    h('div', { class: 'thumb' },
      h('div', { class: 'folder-icon' }),
      h('div', { class: 'check', role: 'checkbox', title: 'Select everything in this folder' }),
      open),
    h('div', { class: 'item-title', text: post.name, title: post.name }),
    h('div', { class: 'photo-info' }));
}

function photoCard(media) {
  const video = media.kind === 'video';
  return h('div', { class: 'card', dataset: { id: media.key } },
    h('div', { class: 'thumb' },
      video && !media.thumb ? h('div', { class: 'ph', text: '▶ Video' }) : thumbImage(media.thumb),
      h('div', { class: 'check', role: 'checkbox', title: 'Select' }),
      h('span', { class: 'badge', text: `${video ? '▶ ' : ''}#${media.num}` })),
    media.name || media.title
      ? h('div', { class: 'item-title', text: media.name || media.title, title: media.name || media.title })
      : null,
    h('div', { class: 'photo-info' }));
}

/* Keys of every file the current choices would download. */
function plan() {
  const data = state.data;
  if (!data) return [];
  const keys = [];
  const take = (post, chosen) => {
    const filtered = pickable(post);
    for (const m of post.media) {
      if (!wanted(m.kind)) continue;
      if (filtered && m.kind !== 'audio' && !chosen(m)) continue;
      keys.push(m.key);
    }
  };
  if (state.mode === 'tree') {
    for (const post of data.posts) {
      for (const m of post.media) {
        if (state.selected.has(m.key) && wanted(m.kind)) keys.push(m.key);
      }
    }
  } else if (state.mode === 'photos') {
    take(data.posts[0], (m) => state.selected.has(m.key));
  } else {
    for (const post of data.posts) {
      if (state.selected.has(post.id)) take(post, (m) => isPicked(post, m));
    }
  }
  if (data.avatar && state.kinds.avatar) keys.push(data.avatar.key);
  return keys;
}

function photoInfo(media) {
  return [dims(media), sizeText([media])].filter(Boolean).join(' · ');
}

function postInfo(post) {
  if (pickable(post)) {
    const items = itemsOf(post);
    const sizes = new Set(items.map(dims));
    const shape = sizes.size === 1 ? [...sizes][0] : items.some(dims) ? 'mixed sizes' : '';
    const chosen = items.filter((m) => isPicked(post, m));
    return [shape, sizeText(chosen)].filter(Boolean).join(' · ');
  }
  const video = post.media.find((m) => m.kind === 'video');
  if (video) return [dims(video), sizeText([video])].filter(Boolean).join(' · ');
  return sizeText(post.media);
}

function paintFolder(card, files) {
  const chosen = files.filter((m) => state.selected.has(m.key)).length;
  card.classList.toggle('partial', chosen > 0 && chosen < files.length);
  card.classList.toggle('dim', files.length > 0 && !files.some((m) => wanted(m.kind)));
  const what = files.length ? itemsLabel(files) : 'empty';
  card.querySelector('.photo-info').textContent = [
    chosen && chosen < files.length ? `${chosen} of ${files.length} selected` : what,
    sizeText(files),
  ].filter(Boolean).join(' · ');
}

function paint() {
  const selected = state.mode === 'tree' ? treeSet : state.selected;
  for (const [id, card] of state.cards) {
    card.classList.toggle('selected', selected.has(id));
    card.querySelector('.check')?.setAttribute('aria-checked', String(selected.has(id)));
    if (state.mode === 'tree' && state.under.has(id)) {
      paintFolder(card, state.under.get(id));
      continue;
    }
    if (state.mode !== 'posts') {
      const media = state.mediaByKey.get(id);
      if (media) card.querySelector('.photo-info').textContent = photoInfo(media);
      continue;
    }
    const post = state.postById.get(id);
    if (!post) continue;
    card.classList.toggle('dim', !post.media.some((m) => wanted(m.kind)));
    card.querySelector('.info').textContent = postInfo(post);
    const pick = card.querySelector('.pick');
    if (pick) {
      const items = itemsOf(post);
      const chosen = items.filter((m) => isPicked(post, m)).length;
      pick.textContent = chosen === items.length
        ? itemsLabel(items)
        : `${chosen}/${items.length} picked`;
      pick.classList.toggle('partial', chosen !== items.length);
    }
  }

  // "Select all" is about what's on screen; in a folder that includes
  // everything below it. The count is about the whole scan.
  const tree = state.mode === 'tree';
  const ids = tree
    ? (state.under.get(state.folder) || []).map((m) => m.key)
    : currentItems().map((item) => item.id);
  const count = ids.filter((id) => state.selected.has(id)).length;
  els.selectAll.checked = count > 0 && count === ids.length;
  els.selectAll.indeterminate = count > 0 && count < ids.length;

  const keys = plan();
  const unit = tree ? 'files' : state.mode === 'photos' ? 'items' : 'posts';
  const total = tree ? state.mediaByKey.size : ids.length;
  const chosen = tree ? state.selected.size : count;
  els.summary.textContent = `(${chosen} of ${total} ${unit} selected)`;

  // The button says exactly what a click will download.
  const working = state.jobRunning || state.jobStarting;
  markBusy(els.download, working, state.jobRunning ? 'Downloading…' : 'Starting…');
  if (!working) {
    const size = sizeText(keys.map((k) => state.mediaByKey.get(k)).filter(Boolean));
    els.download.textContent = keys.length
      ? `Download ${plural(keys.length, 'file')}` + (size ? ` · ${size}` : '')
      : 'Select something to download';
    els.download.disabled = !keys.length;
  }
}

// ---------------------------------------------------------------- file sizes

/* Sizes come from HEAD requests, so they're only asked for cards that
   scroll into view (plus the open photo picker). */
const sizeQueue = new Set();
let sizeTimer = null;

const sizeObserver = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    sizeObserver.unobserve(entry.target);
    const id = entry.target.dataset.id;
    const media = state.mediaByKey.has(id)
      ? [state.mediaByKey.get(id)]
      : state.postById.get(id)?.media || [];
    for (const m of media) {
      if (sizeOf(m) === undefined) sizeQueue.add(m.key);
    }
  }
  if (sizeQueue.size && !sizeTimer) sizeTimer = setTimeout(loadSizes, 250);
}, { rootMargin: '300px' });

async function loadSizes() {
  sizeTimer = null;
  const scan = state.scanId;
  const keys = [...sizeQueue].slice(0, 150);
  keys.forEach((k) => sizeQueue.delete(k));
  try {
    const found = await api('/api/sizes', { scan, keys });
    if (scan !== state.scanId) return;
    for (const key of keys) state.sizes.set(key, found[key] ?? null);
  } catch {
    for (const key of keys) state.sizes.set(key, null);
  }
  paint();
  paintPicker();
  if (sizeQueue.size) sizeTimer = setTimeout(loadSizes, 100);
}

// ---------------------------------------------------------------- photo picker

let pickerPost = null;
const pickerSet = new Set();

const pickerSelection = bindSelection(els.pickerGrid, {
  ids: () => (pickerPost ? itemsOf(pickerPost).map((m) => m.key) : []),
  set: () => pickerSet,
  onChange: paintPicker,
});

function openPicker(postId) {
  const post = state.postById.get(postId);
  if (!post) return;
  pickerPost = post;
  pickerSet.clear();
  for (const m of itemsOf(post)) if (isPicked(post, m)) pickerSet.add(m.key);
  els.pickerTitle.textContent = [fmtDate(post.ts), post.desc || 'Post'].filter(Boolean).join(' · ');
  els.pickerGrid.replaceChildren(...itemsOf(post).map(photoCard));
  for (const card of els.pickerGrid.children) sizeObserver.observe(card);
  pickerSelection.reset();
  paintPicker();
  els.picker.showModal();
  els.picker.scrollTop = 0;
  els.pickerGrid.focus({ preventScroll: true });
}

function paintPicker() {
  if (!pickerPost) return;
  const total = itemsOf(pickerPost).length;
  for (const card of els.pickerGrid.children) {
    card.classList.toggle('selected', pickerSet.has(card.dataset.id));
    const media = state.mediaByKey.get(card.dataset.id);
    if (media) card.querySelector('.photo-info').textContent = photoInfo(media);
  }
  els.pickerCount.textContent = `${pickerSet.size}/${total} selected`;
  els.pickerAll.checked = pickerSet.size === total;
  els.pickerAll.indeterminate = pickerSet.size > 0 && pickerSet.size < total;
}

function closePicker() {
  const post = pickerPost;
  if (!post) return;
  if (pickerSet.size === itemsOf(post).length) state.photoPick.delete(post.id);
  else state.photoPick.set(post.id, new Set(pickerSet));
  // Choosing photos means wanting the post; choosing none means not.
  if (pickerSet.size) state.selected.add(post.id);
  else state.selected.delete(post.id);
  pickerPost = null;
  els.picker.close();
  paint();
}

els.pickerAll.addEventListener('change', () => {
  if (els.pickerAll.checked) pickerSelection.selectAll();
  else { pickerSet.clear(); paintPicker(); }
});
els.pickerDone.addEventListener('click', closePicker);
els.picker.addEventListener('cancel', (e) => {
  e.preventDefault();
  closePicker();
});

// ---------------------------------------------------------------- downloading

els.dest.addEventListener('change', () => storage('dest', els.dest.value.trim()));

els.chooseDest.addEventListener('click', async () => {
  markBusy(els.chooseDest, true);
  try {
    const { path } = await api('/api/choose-folder', { initial: els.dest.value.trim() });
    if (path) {
      els.dest.value = path;
      storage('dest', path);
    }
  } catch (err) {
    alert(`Couldn't open the folder picker: ${err.message}`);
  } finally {
    markBusy(els.chooseDest, false);
  }
});
els.subfolders.addEventListener('change', () => storage('subfolders', String(els.subfolders.checked)));
els.caption.addEventListener('change', () => storage('caption', String(els.caption.checked)));

els.download.addEventListener('click', async () => {
  const keys = plan();
  if (!keys.length) return;
  const dest = state.android ? '' : els.dest.value.trim();
  storage('dest', dest);
  state.jobStarting = true;
  paint();
  try {
    const { id } = await api('/api/download', {
      scan: state.scanId, keys, dest,
      subfolders: els.subfolders.checked, caption: els.caption.checked,
    });
    state.jobId = id;
    state.jobRunning = true;
    native?.downloadStarted();
    els.job.hidden = false;
    els.jobErrors.hidden = true;
    els.jobCancel.hidden = false;
    els.jobClose.hidden = true;
    paint();
    pollJob();
  } catch (err) {
    alert(`Couldn't start the download: ${err.message}`);
  } finally {
    state.jobStarting = false;
    paint();
  }
});

function fmtTime(seconds) {
  const s = Math.max(Math.round(seconds), 1);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

/* One row per file being downloaded: how far, how fast, or why it waits. */
function fileProgress(file) {
  const share = file.total ? Math.min(file.done / file.total, 1) : 0;
  const amount = file.total
    ? `${fmtBytes(file.done)} of ${fmtBytes(file.total)} · ${Math.floor(share * 100)}%`
    : file.done ? fmtBytes(file.done) : '';
  let status;
  if (file.state === 'retrying') {
    status = `${file.note}. Trying again in ${file.retry_in} s (try ${file.attempt} of ${file.attempts})`;
  } else if (file.state === 'stalled') {
    status = `Stuck: no data for ${fmtTime(file.idle)} (reconnects at ${file.reconnect_after} s)`;
  } else if (file.state === 'connecting') {
    status = file.idle > 3 ? `Waiting for the server (${fmtTime(file.idle)})` : 'Connecting…';
  } else {
    status = [`${fmtBytes(file.speed)}/s`,
      file.total && file.speed > 0 && `${fmtTime((file.total - file.done) / file.speed)} left`,
    ].filter(Boolean).join(' · ');
  }
  const bar = h('div');
  bar.style.width = `${share * 100}%`;
  return h('div', { class: `job-file ${file.state}` },
    h('div', { class: 'job-file-name', text: file.name, title: file.name }),
    h('div', { class: 'bar' }, bar),
    h('div', { class: 'job-file-info' },
      h('span', { class: 'muted', text: amount }),
      h('span', { class: 'job-file-status', text: status })));
}

async function pollJob() {
  const id = state.jobId;
  let job;
  try {
    job = await api(`/api/job/${id}`);
  } catch (err) {
    els.jobTitle.textContent = `Error: ${err.message}`;
    return;
  }
  if (id !== state.jobId) return;

  const finished = job.done + job.skipped + job.failed;
  const running = job.status === 'running';
  els.jobBar.style.width = `${job.total ? (finished / job.total) * 100 : 0}%`;
  els.jobTitle.textContent = running
    ? `Downloading ${finished}/${job.total}`
    : { done: 'Done', cancelled: 'Cancelled', error: 'Stopped by an error' }[job.status];
  const byBytes = job.sizes_known && job.size_total > 0;
  if (byBytes) {
    const share = job.status === 'done' ? 1 : job.size_done / job.size_total;
    els.jobBar.style.width = `${share * 100}%`;
  }
  els.jobFiles.replaceChildren(...(running ? job.active.map(fileProgress) : []));
  els.jobDetail.textContent = [
    `${job.done} new`,
    job.skipped && `${job.skipped} already there`,
    job.failed && `${job.failed} failed`,
    running && byBytes
      ? `${fmtBytes(job.size_done)} of ${fmtBytes(job.size_total)}`
      : fmtBytes(job.bytes),
    running && `${fmtBytes(job.speed)}/s`,
    running && byBytes && job.speed > 0 && `${fmtTime((job.size_total - job.size_done) / job.speed)} left`,
    running && job.queued > 0 && `${job.queued} waiting`,
  ].filter(Boolean).join(' · ');
  els.jobCurrent.textContent = running ? '' : job.folder;

  if (job.errors.length) {
    els.jobErrors.hidden = false;
    els.jobErrors.querySelector('summary').textContent = `${job.failed} failed: show details`;
    els.jobErrors.querySelector('ul').replaceChildren(
      ...job.errors.map(([name, message]) => h('li', { text: `${name || '(job)'}: ${message}` })));
  }

  if (running) {
    setTimeout(pollJob, 700);
  } else {
    state.jobRunning = false;
    markBusy(els.jobCancel, false);
    els.jobCancel.hidden = true;
    els.jobClose.hidden = false;
    paint();
  }
}

els.jobCancel.addEventListener('click', () => {
  if (!state.jobId) return;
  markBusy(els.jobCancel, true, 'Cancelling…');
  api(`/api/job/${state.jobId}/cancel`, {}).catch(() => markBusy(els.jobCancel, false));
});
els.jobOpen.hidden = false;
els.jobOpen.addEventListener('click', async () => {
  if (native) { native.openDownloads(); return; }
  if (!state.jobId) return;
  markBusy(els.jobOpen, true, 'Opening…');
  try {
    await api(`/api/job/${state.jobId}/open`, {});
  } catch (err) {
    alert(err.message);
  } finally {
    markBusy(els.jobOpen, false);
  }
});
els.jobClose.addEventListener('click', () => { els.job.hidden = true; });

// ---------------------------------------------------------------- accounts

els.openSettings.addEventListener('click', () => {
  els.settingsList.replaceChildren(
    h('p', { class: 'muted loading' }, h('span', { class: 'spinner' }), ' Loading accounts…'));
  els.settings.showModal();
  loadSettings();
});
els.settingsClose.addEventListener('click', () => els.settings.close());

async function loadSettings(notes = {}) {
  try {
    const data = await api('/api/settings');
    renderSettings(data, notes);
    // Logins saved before names were looked up get theirs filled in once.
    if (data.platforms.some(needsName)) {
      renderSettings(await api('/api/settings/names', {}), notes);
    }
  } catch (err) {
    els.settingsList.replaceChildren(h('p', { class: 'error', text: err.message }));
  }
}

const needsName = (p) => p.source && !p.username && !p.lookup_failed && p.id !== 'imgur';

function loginStatus(platform) {
  if (!platform.source && state.android) return { text: 'Not logged in', tone: '' };
  if (state.android && (platform.expired || platform.rejected)) {
    return { text: `${platform.name} rejected this login. Log in again.`, tone: 'bad' };
  }
  if (!platform.source) {
    return platform.reread
      ? { text: 'Read from browser once more to finish setting up this login.', tone: 'warn' }
      : { text: 'Not logged in', tone: '' };
  }
  const who = platform.username
    ? `Logged in as @${platform.username}`
    : needsName(platform) ? 'Logged in (checking account…)' : 'Logged in';
  const via = platform.browser_name ? ` via ${platform.browser_name}` : '';
  if (platform.expired) {
    return { text: `Login expired on ${fmtDate(platform.expires)}. Sign in again, then read again.`, tone: 'bad' };
  }
  if (platform.rejected) {
    return { text: `${platform.name} rejected this login. Sign in again${via.replace(' via', ' in')}, then read again.`, tone: 'bad' };
  }
  const soon = platform.expires && platform.expires - Date.now() / 1000 < 7 * 86400;
  const until = platform.expires ? ` · valid until ${fmtDate(platform.expires)}` : '';
  return {
    text: who + via + until + (soon ? ' (expires soon: sign in again and read again)' : ''),
    tone: soon ? 'warn' : 'ok',
  };
}

function button(text, onClick) {
  const el = h('button', { type: 'button', text });
  el.addEventListener('click', onClick);
  return el;
}

const CHROMIUM = new Set(['chrome', 'edge', 'brave', 'vivaldi', 'opera']);

/* Android: no browser to read; each platform logs in inside the app. */
function appAccount(platform, note) {
  const status = loginStatus(platform);
  return h('div', { class: 'platform' },
    h('div', { class: 'platform-head' },
      h('span', { class: 'platform-name', text: platform.name }),
      h('span', { class: `platform-status ${status.tone}`, text: status.text })),
    h('div', { class: 'platform-actions' },
      button(platform.source ? 'Log in again' : 'Log in', () => native.login(platform.id)),
      platform.source
        ? button('Log out', (e) => {
          native.logout();
          change('/api/settings/clear', { platform: platform.id }, platform.id,
            e.currentTarget, 'Logging out…');
        })
        : null),
    note ? h('div', { class: note.error ? 'error' : 'note', text: note.error || note.text }) : null);
}

function renderSettings(data, notes) {
  if (state.android) {
    els.settingsList.replaceChildren(...data.platforms.map((p) => appAccount(p, notes[p.id])));
    return;
  }
  if (!data.browsers.length) {
    els.settingsList.replaceChildren(h('p', { class: 'error',
      text: 'No supported browser found (Firefox, Chrome, Edge, Brave, Vivaldi, Opera).' }));
    return;
  }
  const remembered = storage('browser');
  els.settingsList.replaceChildren(...data.platforms.map((platform) => {
    const status = loginStatus(platform);
    const note = notes[platform.id];
    const browser = h('select', { title: 'Browser you sign in with' },
      ...data.browsers.map((b) => h('option', { value: b.id, text: b.name })));
    const preferred = platform.browser || remembered;
    if (data.browsers.some((b) => b.id === preferred)) browser.value = preferred;

    const tip = h('div', { class: 'hint muted' });
    const updateTip = () => {
      const name = browser.selectedOptions[0].textContent;
      tip.textContent = CHROMIUM.has(browser.value)
        ? `Sign in on the login page, then close ${name} completely before reading. ` +
          `${name} locks its cookies while it's open. Downloads use the saved copy afterwards.`
        : `Sign in on the login page, then read. ${name} can stay open.`;
    };
    browser.addEventListener('change', () => {
      storage('browser', browser.value);
      updateTip();
    });
    updateTip();

    const login = button('Open login page', async (e) => {
      const trigger = e.currentTarget;
      markBusy(trigger, true, 'Opening…');
      try {
        const { opened_in: openedIn } = await api('/api/settings/login',
          { platform: platform.id, browser: browser.value });
        message.className = 'note';
        message.textContent = openedIn
          ? `Opened in ${openedIn}. Sign in there, then come back and click Read from browser.`
          : 'Opened in your default browser. Sign in there, then come back and click Read from browser.';
        message.hidden = false;
      } catch (err) {
        message.className = 'error';
        message.textContent = err.message;
        message.hidden = false;
      } finally {
        markBusy(trigger, false);
      }
    });
    const message = h('div', {
      class: note?.error ? 'error' : 'note',
      text: note?.error || note?.text || '',
      hidden: !note,
    });

    return h('div', { class: 'platform' },
      h('div', { class: 'platform-head' },
        h('span', { class: 'platform-name', text: platform.name }),
        h('span', { class: `platform-status ${status.tone}`, text: status.text })),
      h('div', { class: 'platform-actions' },
        browser,
        login,
        button('Read from browser', (e) =>
          change('/api/settings/browser', { platform: platform.id, browser: browser.value },
            platform.id, e.currentTarget, 'Reading…')),
        platform.source
          ? button('Log out', (e) =>
            change('/api/settings/clear', { platform: platform.id }, platform.id,
              e.currentTarget, 'Logging out…'))
          : null),
      tip,
      message);
  }));
}

async function change(path, body, platform, trigger, label) {
  // One account change at a time: the list is re-rendered when it finishes.
  for (const control of els.settingsList.querySelectorAll('button, select')) {
    control.disabled = true;
  }
  if (trigger) markBusy(trigger, true, label);
  try {
    renderSettings(await api(path, body), {});
  } catch (err) {
    await loadSettings({ [platform]: { error: err.message } });
  }
}

// ---------------------------------------------------------------- updates

els.openUpdates.addEventListener('click', () => {
  els.updatesList.replaceChildren(
    h('p', { class: 'muted loading' }, h('span', { class: 'spinner' }), ' Checking versions…'));
  els.updates.showModal();
  loadUpdates(false);
});
els.updatesClose.addEventListener('click', () => els.updates.close());
els.updatesCheck.addEventListener('click', async () => {
  markBusy(els.updatesCheck, true, 'Checking…');
  await loadUpdates(true);
  markBusy(els.updatesCheck, false);
});

async function loadUpdates(refresh, notes = {}) {
  if (state.android) await checkAppUpdate(refresh);
  try {
    renderUpdates(await api(`/api/updates${refresh ? '?refresh=1' : ''}`), notes);
  } catch (err) {
    els.updatesList.replaceChildren(h('p', { class: 'error', text: err.message }));
  }
}

function renderUpdates(data, notes) {
  els.updatesDot.hidden = !data.packages.some((p) => p.update);
  els.updatesRestart.hidden = !data.restart;
  els.updatesList.replaceChildren(...(state.android ? [appVersionRow()] : []), ...data.packages.map((pkg) => {
    let status;
    let tone = '';
    if (pkg.restart) {
      status = `${pkg.active ? `Version ${pkg.active}` : 'The bundled version'} is ready: restart to use it.`;
      tone = 'warn';
    } else if (pkg.update) {
      status = `Using ${pkg.running} · ${pkg.latest} is available`;
      tone = 'warn';
    } else if (pkg.latest) {
      status = `Using ${pkg.running} · up to date`;
      tone = 'ok';
    } else {
      status = `Using ${pkg.running}` + (pkg.error ? ` · couldn't check for updates (${pkg.error})` : '');
    }
    const note = notes[pkg.name];
    return h('div', { class: 'platform' },
      h('div', { class: 'platform-head' },
        h('span', { class: 'platform-name', text: pkg.name }),
        h('span', { class: `platform-status ${tone}`, text: status })),
      h('div', { class: 'platform-actions' },
        pkg.update ? button(`Update to ${pkg.latest}`, (e) =>
          updateAction('/api/updates/install', pkg.name, e.currentTarget, 'Updating and testing…')) : null,
        pkg.can_revert ? button(pkg.previous ? `Revert to ${pkg.previous}` : 'Revert to bundled version', (e) =>
          updateAction('/api/updates/revert', pkg.name, e.currentTarget, 'Reverting…')) : null),
      note ? h('div', { class: note.error ? 'error' : 'note', text: note.error || note.text }) : null);
  }));
}

async function updateAction(path, name, trigger, label) {
  for (const control of els.updatesList.querySelectorAll('button')) control.disabled = true;
  markBusy(trigger, true, label);
  try {
    renderUpdates(await api(path, { name }), {});
  } catch (err) {
    await loadUpdates(false, { [name]: { error: err.message } });
  }
}

els.restartNow.addEventListener('click', async () => {
  markBusy(els.restartNow, true, 'Restarting…');
  if (native) { native.restart(); return; }
  try {
    await api('/api/restart', {});
  } catch (err) {
    markBusy(els.restartNow, false);
    alert(err.message);
    return;
  }
  // In the app window the old window closes and a new one opens; in a
  // browser tab, wait for the new server and reload.
  await new Promise((r) => setTimeout(r, 1500));
  for (let i = 0; i < 40; i++) {
    try {
      await api('/api/config');
      location.reload();
      return;
    } catch {
      await new Promise((r) => setTimeout(r, 500));
    }
  }
});

els.quitApp.addEventListener('click', async () => {
  markBusy(els.quitApp, true, 'Quitting…');
  try {
    await api('/api/quit', {});
  } catch { /* already gone */ }
  document.body.replaceChildren(h('div', { class: 'closed' },
    h('h1', { text: 'Media Downloader has stopped' }),
    h('p', { class: 'muted', text: 'You can close this tab. Start the app again to use it.' })));
});

// ---------------------------------------------------------------- app updates (Android)

async function checkAppUpdate(refresh) {
  try {
    state.appUpdate = await api(`/api/app-update${refresh ? '?refresh=1' : ''}`);
  } catch { /* offline: try again next time */ }
  const found = state.appUpdate?.update ? state.appUpdate.latest : null;
  els.updatesDot.hidden = !found;
  els.banner.hidden = !found || storage('dismissed') === found.version;
  if (found) els.bannerText.textContent = `Version ${found.version} is available`;
}

function appVersionRow() {
  const info = state.appUpdate;
  let text = 'Checking…';
  let tone = '';
  if (info?.update) {
    text = `Using ${info.current} · ${info.latest.version} is available`;
    tone = 'warn';
  } else if (info?.latest) {
    text = `Using ${info.current} · up to date`;
    tone = 'ok';
  } else if (info) {
    text = `Using ${info.current}` + (info.error ? ' · couldn\'t check for updates' : '');
  }
  return h('div', { class: 'platform' },
    h('div', { class: 'platform-head' },
      h('span', { class: 'platform-name', text: 'This app' }),
      h('span', { class: `platform-status ${tone}`, text })),
    info?.update
      ? h('div', { class: 'platform-actions' },
        button(`Download ${info.latest.version}`, () => native.openUrl(info.latest.url)))
      : null,
    info?.update && info.latest.notes
      ? h('div', { class: 'hint muted notes', text: info.latest.notes })
      : null);
}

els.bannerGet.addEventListener('click', () => native.openUrl(state.appUpdate.latest.url));
els.bannerClose.addEventListener('click', () => {
  storage('dismissed', state.appUpdate.latest.version);
  els.banner.hidden = true;
});

// ---------------------------------------------------------------- called by the Android app

window.appBack = () => {
  if (els.picker.open) { closePicker(); return true; }
  for (const dialog of [els.settings, els.updates]) {
    if (dialog.open) { dialog.close(); return true; }
  }
  if (state.mode === 'tree') {
    const parent = state.postById.get(state.folder)?.parent;
    if (parent) { openFolder(parent); return true; }
  }
  return false;
};

window.appShare = (text) => {
  for (const dialog of [els.picker, els.settings, els.updates]) if (dialog.open) dialog.close();
  els.platform.value = 'auto';
  updatePlaceholder();
  els.url.value = (text.match(/https?:\/\/\S+/g) || [text]).join('\n');
  fitUrl();
  els.password.value = '';
  startScan();
};

window.onLoginDone = () => { if (els.settings.open) loadSettings(); };

function setUpAndroid() {
  state.android = true;
  document.body.classList.add('android');
  $('.dest-field').replaceChildren(h('span', { class: 'muted', text: 'Saves to Download/MediaDownloader' }));
  els.jobOpen.textContent = 'Downloads';
  $('#settings .picker-head .hint').textContent =
    'Tap Log in, sign in on the page that opens, then tap Save login. The login is stored only ' +
    'on this phone. Some sites refuse logins from inside an app, especially “Sign in with Google”.';
  $('#updates .picker-head .hint').textContent =
    'New app versions come from GitHub. gallery-dl and yt-dlp do the downloading and can be ' +
    'updated on their own.';
}

// ---------------------------------------------------------------- startup

function layout() {
  els.toolbar.style.top = `${els.header.offsetHeight + 8}px`;
}
window.addEventListener('resize', layout);

(async function init() {
  layout();
  const saved = storage('dest');
  let config = {};
  try { config = await api('/api/config'); } catch { /* defaults below */ }
  els.dest.value = config.android ? '' : saved || config.dest || '';
  if (config.android) {
    setUpAndroid();
    checkAppUpdate(false);
  }
  // In its own window the app stops when the window closes; in a browser
  // tab it needs an explicit way out.
  els.quitApp.hidden = config.has_window !== false;
  if (config.version) document.querySelector('#app-version').textContent = `· Media Downloader ${config.version}`;
  if (!config.android) {
    api('/api/updates').then((data) => {
      els.updatesDot.hidden = !data.packages.some((p) => p.update);
    }).catch(() => {});
  }
  els.subfolders.checked = storage('subfolders') !== 'false';
  els.caption.checked = storage('caption') !== 'false';
  const section = storage('section');
  if (section && els.section.querySelector(`option[value="${section}"]`)) els.section.value = section;
  const platform = storage('platform');
  if (platform && els.platform.querySelector(`option[value="${platform}"]`)) {
    els.platform.value = platform;
  }
  updatePlaceholder();
  els.url.focus();
})();
