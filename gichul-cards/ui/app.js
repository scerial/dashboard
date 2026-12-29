import { loadExams, loadExam } from './data.js';
import { Store } from './store.js';
import { el, renderCard, fitCard, RESULT } from './card.js';
import { Menu } from './menu.js';
import { Strip } from './strip.js';

const $ = id => document.getElementById(id);
const stage = $('stage');
const MARK = { left: '아직 안 나눔', again: '다시 볼 문제', cue: '보면 아는 문제', known: '아는 문제', all: '전체' };
const calm = matchMedia('(prefers-reduced-motion:reduce)');

let exams = [];
let exam = null;
let store = null;
let queue = [];
let at = 0;
let side = 'front';
let past = [];
let moving = false;
let armed = 0;
let viewing = false;
let beside = 0;
let filter = { subjects: [], results: [], mark: 'left', shuffle: false };

const byId = id => exam.questions.find(q => q.id === id);
const current = () => byId(queue[at]);

const matches = q => (!filter.subjects.length || filter.subjects.includes(q.subject))
  && (!filter.results.length || filter.results.includes(q.result))
  && (filter.mark === 'all' || (store.get(q.id) ?? 'left') === filter.mark);

function deal() {
  queue = exam.questions.filter(matches).map(q => q.id);
  if (filter.shuffle) {
    for (let i = queue.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [queue[i], queue[j]] = [queue[j], queue[i]];
    }
  }
  at = 0;
  side = 'front';
  past = [];
}

const tally = () => {
  const t = { again: 0, cue: 0, known: 0 };
  for (const q of exam.questions) {
    const v = store.get(q.id);
    if (v in t) t[v]++;
  }
  return { ...t, left: exam.questions.length - t.again - t.cue - t.known };
};

function finish() {
  const t = tally();
  const go = (label, mark, main) => {
    const b = el('button', main ? 'main' : '', label);
    b.type = 'button';
    b.onclick = () => { filter = { ...filter, subjects: [], results: [], mark }; deal(); draw(); };
    return b;
  };
  const row = (name, n) => el('div', '', el('dt', '', name), el('dd', '', String(n)));
  return el('article', 'card end s1',
    el('h2', '', queue.length ? '이 묶음을 다 봤습니다' : '조건에 맞는 카드가 없습니다'),
    el('dl', '', row('다시', t.again), row('보면 알아요', t.cue), row('알아요', t.known), row('안 나눔', t.left)),
    t.again ? go(`다시 볼 문제 ${t.again}개 보기`, 'again', true) : null,
    t.cue ? go(`보면 아는 문제 ${t.cue}개 보기`, 'cue', !t.again) : null,
    t.left ? go(`안 나눈 문제 ${t.left}개 보기`, 'left', !t.again && !t.cue) : null,
    go(`전체 ${exam.questions.length}문제 보기`, 'all', !t.again && !t.cue && !t.left));
}

const make = (id, face) => renderCard(byId(id), { base: exam.images, side: face, picked: store.shown(id), hasAttempt: exam.hasAttempt, guessed: store.guessed(id) });

function pages(q) {
  const top = q ? make(q.id, side) : finish();
  top.classList.add('now');
  stage.replaceChildren(top);
  if (!q) return;
  fitCard(top);
  clearTimeout(beside);
  beside = setTimeout(() => { if (viewing && !moving && !drag) [-1, 1].forEach(neighbor); }, 140);
}

function neighbor(dir) {
  const id = queue[at + dir];
  const there = stage.querySelector(dir < 0 ? '.before' : '.after');
  if (there || id === undefined) return there;
  const card = make(id, side);
  card.classList.add('beside', dir < 0 ? 'before' : 'after');
  card.inert = true;
  card.style.transform = `translateX(${dir * stage.clientWidth}px)`;
  stage.append(card);
  fitCard(card);
  return card;
}

function page(dir) {
  if (!current() || moving) return;
  const next = neighbor(dir);
  const now = stage.querySelector('.now');
  const done = () => { moving = false; if (next) at += dir; draw(); if (next) $('live').textContent = `${current().id}번 ${side === 'back' ? '정답과 해설' : '문제'}`; };
  if (!next) { now.style.transform = ''; return; }
  if (calm.matches) return done();
  moving = true;
  void next.offsetWidth;
  next.classList.add('slide');
  now.classList.add('slide');
  now.style.transform = `translateX(${-dir * stage.clientWidth}px)`;
  next.style.transform = 'translateX(0)';
  setTimeout(done, 230);
}

function film(scrub) {
  const on = viewing && queue.length > 0;
  $('film').hidden = !on;
  if (on) strip.show(queue.map(byId), at, { base: exam.images, mark: id => store.get(id), scrub });
}

const strip = new Strip($('film'), (i, scrub) => {
  if (moving || drag || i === at) return;
  at = i;
  draw(scrub);
});

function look() {
  if (!exam || moving) return;
  viewing = !viewing;
  if (viewing) at = Math.max(0, Math.min(at, queue.length - 1));
  strip.jumped = true;
  draw();
  $('live').textContent = viewing ? '열람 모드입니다. 좌우로 밀면 앞뒤 문제로 넘어가고, 카드를 누르면 정답이 보입니다' : '분류 모드로 돌아왔습니다';
  if (viewing && current() && !flipped()) hint();
}

const flipped = on => {
  try {
    if (on) localStorage.setItem('gichul-cards:flipped', '1');
    return localStorage.getItem('gichul-cards:flipped') === '1';
  } catch { return true; }
};

function hint() {
  $('hint').hidden = false;
  clearTimeout(hint.timer);
  hint.timer = setTimeout(() => { $('hint').hidden = true; }, 3600);
}

function deck(q) {
  stage.replaceChildren();
  const more = queue.length - at - 1;
  if (more > 1) stage.append(el('div', 'card blank'));
  if (more > 0) {
    const next = make(queue[at + 1], 'front');
    next.classList.add('next');
    next.inert = true;
    stage.append(next);
  }
  const top = q ? make(q.id, side) : finish();
  top.classList.add('now');
  stage.append(top);
  stage.querySelectorAll('.card:not(.blank):not(.end)').forEach(fitCard);
}

const tint = document.querySelector('meta[name=theme-color]');

function paintBar() {
  const edge = $('edge');
  const color = getComputedStyle(edge).backgroundColor;
  if (color === tint.content) return;
  tint.content = color;
  edge.replaceWith(edge.cloneNode());
}

matchMedia('(prefers-color-scheme:dark)').addEventListener('change', paintBar);

function draw(scrub = false) {
  const q = current();
  document.body.className = (q ? `s${(q.subject - 1) % 5 + 1}` : 's1') + (viewing ? ' view' : '');
  paintBar();
  document.querySelector('nav').hidden = viewing;
  $('view').setAttribute('aria-pressed', viewing);
  $('hint').hidden ||= !viewing;
  film(scrub);
  (viewing ? pages : deck)(q);
  $('count').replaceChildren(el('strong', '', exam.title), el('span', '', q ? `${at + 1} / ${queue.length}` : `${queue.length} / ${queue.length}`));
  $('flip').textContent = side === 'front' ? '정답 보기' : '문제 보기';
  for (const id of ['again', 'cue', 'known', 'flip']) $(id).disabled = !q;
  $('undo').disabled = !past.length;
}

function flip() {
  if (!current() || moving) return;
  side = side === 'front' ? 'back' : 'front';
  if (viewing) { flipped(true); $('hint').hidden = true; }
  draw();
  if (!calm.matches) stage.querySelector('.now').classList.add('turn');
  $('live').textContent = side === 'back' ? `${current().id}번 정답은 ${current().answer}번` : `${current().id}번 문제`;
}

function judge(value) {
  const q = current();
  if (!q || moving) return;
  past.push({ id: q.id, was: store.get(q.id), at, side, shown: store.shown(q.id) });
  store.hide(q.id);
  store.set(q.id, { v: value });
  $('live').textContent = `${q.id}번을 ${MARK[value]}로 옮겼습니다`;
  const card = stage.querySelector('.now');
  const done = () => { moving = false; at++; side = 'front'; draw(); };
  if (calm.matches) return done();
  moving = true;
  const far = innerWidth * .9 + 200;
  const [cls, move] = {
    again: ['toleft', `translate(${-far}px, 30px) rotate(-18deg)`],
    known: ['toright', `translate(${far}px, 30px) rotate(18deg)`],
    cue: ['toup', `translate(0, ${-(innerHeight + 200)}px)`]
  }[value];
  card.classList.add('fly', cls);
  card.style.transform = move;
  setTimeout(done, 260);
}

function undo() {
  if (!past.length || moving) return;
  const last = past.pop();
  store.set(last.id, { v: last.was });
  if (last.shown) store.hide(last.id, false);
  at = last.at;
  side = last.side;
  draw();
  $('live').textContent = `${last.id}번으로 되돌렸습니다`;
}

function jump(id) {
  const i = queue.indexOf(id);
  if (i < 0) {
    filter = { subjects: [], results: [], mark: 'all', shuffle: false };
    deal();
  }
  at = queue.indexOf(id);
  side = 'front';
  past = [];
  draw();
}

function resift() {
  if (!exam || moving) return;
  if (viewing) return draw();
  const now = queue[at];
  const rest = queue.slice(at).filter(id => matches(byId(id)));
  const fresh = exam.questions.filter(q => matches(q) && !queue.includes(q.id)).map(q => q.id);
  queue = [...queue.slice(0, at), ...rest, ...fresh];
  if (queue[at] !== now) side = 'front';
  draw();
}

const menu = new Menu({
  view: mark => { filter = { subjects: [], results: [], mark, shuffle: filter.shuffle }; deal(); draw(); },
  jump,
  closed: resift
});

function changed({ ids, here }) {
  menu.update(ids);
  if ($('sheet').open) fillSheet();
  if (here || moving || drag) return;
  if (viewing) return draw();
  if (!past.length && side === 'front' && !$('sheet').open && !menu.open) {
    const now = queue[at];
    deal();
    if (queue.includes(now) && !filter.shuffle && filter.mark !== 'left') at = queue.indexOf(now);
    draw();
  } else if (ids.includes(queue[at])) draw();
}

let drag = null;
stage.addEventListener('pointerdown', e => {
  const card = e.target.closest('.now');
  if (!card || card.classList.contains('end') || moving || e.button) return;
  drag = { id: e.pointerId, x: e.clientX, y: e.clientY, t: e.timeStamp, card, on: false, scrolls: card.classList.contains('tight') || (card.classList.contains('scroll') && Boolean(e.target.closest('.exp'))) };
});
stage.addEventListener('pointermove', e => {
  if (!drag || e.pointerId !== drag.id) return;
  const dx = e.clientX - drag.x;
  const dy = e.clientY - drag.y;
  if (!drag.on) {
    if (Math.hypot(dx, dy) < 9) return;
    if (viewing && Math.abs(dy) > Math.abs(dx)) { drag = null; return; }
    if (Math.abs(dy) > Math.abs(dx) && (dy > 0 || drag.scrolls)) { drag = null; return; }
    drag.on = true;
    drag.card.setPointerCapture(e.pointerId);
    drag.card.classList.add('drag');
  }
  if (viewing) {
    const next = neighbor(dx < 0 ? 1 : -1);
    drag.card.style.transform = `translateX(${next ? dx : dx * .28}px)`;
    stage.querySelectorAll('.beside').forEach(c => {
      const dir = c.classList.contains('before') ? -1 : 1;
      c.classList.remove('slide');
      c.style.transform = `translateX(${dir * stage.clientWidth + dx}px)`;
    });
    return;
  }
  const w = drag.card.clientWidth;
  const up = rising(dx, dy);
  drag.card.style.transform = `translate(${dx}px, ${dy < 0 ? dy : dy * .25}px) rotate(${up ? 0 : dx / w * 12}deg)`;
  stamps(drag.card, up ? 0 : -dx / w * 4, up ? 0 : dx / w * 4, up ? -dy / drag.card.clientHeight * 6 : 0);
});
const rising = (dx, dy) => -dy > Math.abs(dx);
const stamps = (card, l, r, u) => {
  for (const [k, v] of [['--l', l], ['--r', r], ['--u', u]]) card.style.setProperty(k, Math.min(1, Math.max(0, v)));
};
const drop = e => {
  if (!drag || e.pointerId !== drag.id) return;
  const { card, on, x, y, t } = drag;
  drag = null;
  if (!on) return;
  card.classList.remove('drag');
  const dx = e.clientX - x;
  const dy = e.clientY - y;
  const up = rising(dx, dy);
  const far = up ? -dy : Math.abs(dx);
  const fast = far / Math.max(1, e.timeStamp - t) > .6 && far > 40;
  stage.addEventListener('click', stop, { capture: true, once: true });
  setTimeout(() => stage.removeEventListener('click', stop, true), 50);
  if (viewing) {
    const go = e.type === 'pointerup' && !up && (far > card.clientWidth * .2 || (Math.abs(dx) / Math.max(1, e.timeStamp - t) > .4 && far > 24));
    if (go && queue[at + (dx < 0 ? 1 : -1)] !== undefined) return page(dx < 0 ? 1 : -1);
    card.style.transform = '';
    stage.querySelectorAll('.beside').forEach(c => { c.classList.add('slide'); c.style.transform = `translateX(${(c.classList.contains('before') ? -1 : 1) * stage.clientWidth}px)`; });
    return;
  }
  if (e.type === 'pointerup' && (far > (up ? card.clientHeight * .17 : card.clientWidth * .27) || fast)) return judge(up ? 'cue' : dx > 0 ? 'known' : 'again');
  card.style.transform = '';
  stamps(card, 0, 0, 0);
};
const stop = e => { e.stopPropagation(); e.preventDefault(); };
stage.addEventListener('pointerup', drop);
stage.addEventListener('pointercancel', drop);
stage.addEventListener('click', e => {
  if (viewing && e.target.closest('.now:not(.end)')) return flip();
  if (e.target.closest('.now [data-guess]') && !moving) {
    const { id } = current();
    store.set(id, { guess: !store.guessed(id) });
    draw();
    stage.querySelector('.now [data-guess]').focus({ preventScroll: true });
    $('live').textContent = store.guessed(id) ? '찍어서 맞힘으로 표시했습니다' : '맞힘으로 되돌렸습니다';
    return;
  }
  if (e.target.closest('.now [data-redo]') && !moving) {
    store.set(current().id, { pick: null });
    draw();
    $('live').textContent = '고른 답을 지웠습니다';
    return;
  }
  const b = e.target.closest('.now [data-pick]');
  if (!b || moving) return;
  const q = current();
  if (store.shown(q.id)) return;
  store.hide(q.id, false);
  store.set(q.id, { pick: Number(b.dataset.pick) });
  draw();
  $('live').textContent = store.pick(q.id) === q.answer ? '정답입니다' : `오답입니다. 정답은 ${q.answer}번입니다`;
});

function chips(box, items, type, picked, change) {
  box.replaceChildren(...items.map(([value, label], i) => {
    const input = el('input');
    input.type = type;
    input.name = box.id;
    input.id = `${box.id}-${i}`;
    input.checked = picked(value);
    input.onchange = () => { change(value, input.checked); preview(); };
    return el('label', 'chip', input, el('span', '', label));
  }));
}

const toggle = (list, v, on) => on ? [...list, v] : list.filter(x => x !== v);

function preview() {
  const n = exam.questions.filter(matches).length;
  $('start').textContent = n ? `${n}문제 보기` : '조건에 맞는 문제가 없습니다';
  $('start').disabled = !n;
}

function fillSheet() {
  const t = tally();
  $('exam').replaceChildren(...exams.map(x => { const o = el('option', '', x.title); o.value = x.id; o.selected = x.id === exam.id; return o; }));
  $('exam').closest('fieldset').hidden = exams.length < 2;
  chips($('f-subject'), exam.subjects.map(s => [s.id, s.name]), 'checkbox', v => filter.subjects.includes(v), (v, on) => { filter.subjects = toggle(filter.subjects, v, on); });
  chips($('f-result'), Object.entries(RESULT).map(([k, v]) => [k, `${v} ${exam.questions.filter(q => q.result === k).length}`]), 'checkbox', v => filter.results.includes(v), (v, on) => { filter.results = toggle(filter.results, v, on); });
  $('f-result').closest('fieldset').hidden = !exam.hasAttempt;
  const n = { ...t, all: exam.questions.length };
  chips($('f-mark'), Object.entries(MARK).map(([k, v]) => [k, `${v} ${n[k]}`]), 'radio', v => filter.mark === v, v => { filter.mark = v; });
  $('shuffle').checked = filter.shuffle;
  $('grid').replaceChildren(...exam.questions.map(q => {
    const mark = store.get(q.id);
    const b = el('button', mark ?? '', String(q.id));
    b.type = 'button';
    b.setAttribute('aria-label', `${q.id}번${mark ? `, ${MARK[mark]}` : ''}`);
    b.onclick = () => { $('sheet').close(); jump(q.id); };
    return b;
  }));
  $('saved').textContent = { account: '분류는 내 계정에 저장되어 다른 기기에서도 이어집니다', server: '분류는 이 앱의 서버에 저장되어 다른 기기에서도 이어집니다', device: '분류는 이 기기에만 저장됩니다' }[store.mode];
  $('reset').disabled = exam.questions.every(q => !store.get(q.id) && !store.pick(q.id));
  $('reset').textContent = '분류와 답 지우기';
  armed = 0;
  preview();
}

let kept = null;
$('open').onclick = () => {
  if (!exam) return;
  kept = structuredClone(filter);
  fillSheet();
  $('sheet').showModal();
};
const pop = on => { $('pop').hidden = !on; $('burger').setAttribute('aria-expanded', on); };
$('burger').onclick = () => pop($('pop').hidden);
for (const t of ['stack', 'status']) $(`m-${t}`).onclick = () => { $('burger').focus(); pop(false); if (exam) menu.start(t); };
$('home').addEventListener('click', () => pop(false));
$('top').addEventListener('focusout', e => { if (e.relatedTarget && !$('top').contains(e.relatedTarget)) pop(false); });
document.addEventListener('pointerdown', e => { if (!$('top').contains(e.target)) pop(false); });
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || $('pop').hidden) return;
  pop(false);
  $('burger').focus();
});
$('view').onclick = e => { if (e.detail) $('view').blur(); look(); };
$('close').onclick = () => $('sheet').close();
$('sheet').onclick = e => { if (e.target === $('sheet')) $('sheet').close(); };
$('sheet').addEventListener('close', () => { if (kept) filter = kept; kept = null; });
$('shuffle').onchange = e => { filter.shuffle = e.target.checked; };
$('start').onclick = () => { kept = null; $('sheet').close(); deal(); draw(); };
$('grid').addEventListener('click', () => { kept = null; }, true);
$('exam').onchange = e => { kept = null; $('sheet').close(); openExam(e.target.value); };
$('reset').onclick = () => {
  if (!armed) {
    armed = 1;
    $('reset').textContent = '한 번 더 누르면 모두 지웁니다';
    return;
  }
  store.clear();
  past = [];
  fillSheet();
  deal();
  draw();
};
$('undo').onclick = undo;
$('flip').onclick = flip;
$('again').onclick = () => judge('again');
$('cue').onclick = () => judge('cue');
$('known').onclick = () => judge('known');

addEventListener('keydown', e => {
  if ($('sheet').open || menu.open || !exam || e.metaKey || e.ctrlKey || e.altKey) return;
  const keys = viewing ? { ArrowLeft: () => page(-1), ArrowRight: () => page(1) } : { ArrowLeft: () => judge('again'), ArrowRight: () => judge('known'), ArrowUp: () => judge('cue'), z: undo, Z: undo };
  if (e.key === ' ' && (!e.target.closest('button,a') || e.target.closest('.frame'))) { e.preventDefault(); flip(); return; }
  if (!viewing && /^[1-5]$/.test(e.key)) { stage.querySelector(`.now [data-pick="${e.key}"]`)?.click(); return; }
  if (e.key === 'ArrowUp' && e.target.closest('.exp')) return;
  if (keys[e.key]) { e.preventDefault(); keys[e.key](); }
});

let wait = 0;
new ResizeObserver(() => {
  cancelAnimationFrame(wait);
  wait = requestAnimationFrame(() => { if (exam && !moving && !drag) { strip.jumped = true; draw(); } });
}).observe(stage);
document.fonts?.ready.then(() => { if (exam && !moving && !drag) draw(); });

async function openExam(id, saved) {
  const meta = exams.find(x => x.id === id) ?? exams[0];
  const loaded = await loadExam(meta);
  store?.close();
  exam = loaded;
  filter = saved?.filter ?? { subjects: [], results: [], mark: 'left', shuffle: false };
  store = new Store(exam.id);
  store.addEventListener('change', e => changed(e.detail));
  store.addEventListener('mode', () => { if ($('sheet').open) fillSheet(); });
  menu.attach(exam, store);
  deal();
  if (saved?.queue) {
    queue = saved.queue.filter(byId);
    at = Math.min(saved.at, queue.length);
    side = saved.side;
  }
  draw();
}

async function start(saved) {
  try {
    exams = await loadExams();
    await openExam(saved?.exam, saved?.exam ? saved : null);
  } catch {
    $('count').replaceChildren(el('strong', '', '기출 카드'), el('span', '', '불러오지 못함'));
    const p = el('article', 'card end now s1', el('h2', '', '문제 데이터를 불러오지 못했습니다'), el('p', '', '연결을 확인한 뒤 새로고침하세요. 내려받은 폴더라면 파일을 직접 열지 말고 웹 서버로 여세요.'));
    stage.replaceChildren(p);
  }
}

const hot = window.claude?.hot;
hot?.snapshot?.(() => exam ? { exam: exam.id, queue, at, side, filter: kept ?? filter } : {});
if (hot?.ready) hot.ready(start);
else start(hot?.data ?? {});
