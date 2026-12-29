import { el, CIRCLE, RESULT } from './card.js';

const STACK = { again: '다시', cue: '보면 알아요', known: '알아요', left: '안 나눔' };
const TITLE = { stack: '스택 관리', status: '문제별 상황' };
const $ = id => document.getElementById(id);
const two = n => String(n).padStart(2, '0');
const stamp = at => {
  if (!at) return '';
  const d = new Date(at);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;
};
const cell = v => /[",\r\n]/.test(v) ? `"${String(v).replaceAll('"', '""')}"` : String(v);
const button = (cls, label, act) => {
  const b = el('button', cls, label);
  b.type = 'button';
  b.onclick = act;
  return b;
};

export class Menu {
  constructor({ view, jump, closed }) {
    this.view = view;
    this.jump = jump;
    this.box = $('menu');
    this.tab = 'stack';
    this.chosen = new Set();
    this.rows = new Map();
    this.last = null;
    $('menu-close').onclick = () => this.box.close();
    this.box.onclick = e => { if (e.target === this.box) this.box.close(); };
    this.box.addEventListener('close', closed);
    $('move').replaceChildren(...Object.entries(STACK).map(([k, v]) => button(k, v, () => this.move(k))));
    $('back').onclick = () => this.restore();
    $('copy').onclick = () => this.copy();
  }

  get open() { return this.box.open; }

  attach(exam, store) {
    this.exam = exam;
    this.store = store;
  }

  start(tab) {
    this.chosen.clear();
    this.last = null;
    this.store.pull?.();
    this.box.showModal();
    this.show(tab);
  }

  show(tab) {
    this.tab = tab;
    $('menu-title').textContent = TITLE[tab];
    for (const t of Object.keys(TITLE)) $(`p-${t}`).hidden = t !== tab;
    if (tab === 'stack') this.stacks();
    else this.table();
  }

  update(ids) {
    if (!this.open) return;
    if (this.tab === 'stack') return this.stacks();
    ids.forEach(id => this.fill(id));
    this.sum();
  }

  stackOf(id) { return this.store.get(id) ?? 'left'; }

  stacks() {
    $('stacks').replaceChildren(...Object.entries(STACK).map(([k, name]) => {
      const ids = this.exam.questions.map(q => q.id).filter(id => this.stackOf(id) === k);
      const all = ids.length > 0 && ids.every(id => this.chosen.has(id));
      const pick = button('', all ? '선택 풀기' : '모두 선택', () => {
        ids.forEach(id => all ? this.chosen.delete(id) : this.chosen.add(id));
        this.stacks();
      });
      const see = button('', '이 스택 보기', () => { this.box.close(); this.view(k); });
      pick.disabled = see.disabled = !ids.length;
      return el('section', `stack ${k}`,
        el('div', 'bar', el('h3', '', name, el('span', '', String(ids.length))), pick, see),
        ids.length ? el('div', 'nums', ...ids.map(id => this.chip(id, k))) : el('p', 'none', '비어 있습니다'));
    }));
    this.dock();
  }

  chip(id, k) {
    const b = button(k, String(id), () => {
      if (!this.chosen.delete(id)) this.chosen.add(id);
      this.stacks();
      $('stacks').querySelector(`[data-id="${id}"]`).focus();
    });
    b.dataset.id = id;
    b.setAttribute('aria-pressed', this.chosen.has(id));
    b.setAttribute('aria-label', `${id}번 선택`);
    return b;
  }

  dock(text) {
    const n = this.chosen.size;
    $('moved').textContent = n ? `${n}문제를 어디로 옮길까요?` : text ?? (this.last ? $('moved').textContent : '옮길 문제 번호를 고르세요');
    $('back').hidden = !this.last || n > 0;
    for (const b of $('move').children) b.disabled = !n;
  }

  move(k) {
    const ids = [...this.chosen].filter(id => this.stackOf(id) !== k);
    this.last = ids.length ? ids.map(id => [id, this.store.get(id)]) : null;
    this.chosen.clear();
    this.store.set(ids, { v: k === 'left' ? null : k });
    this.stacks();
    this.dock(ids.length ? `${ids.length}문제를 '${STACK[k]}'로 옮겼습니다` : `이미 '${STACK[k]}'에 있습니다`);
  }

  restore() {
    const last = this.last;
    this.last = null;
    for (const v of new Set(last.map(x => x[1]))) this.store.set(last.filter(x => x[1] === v).map(x => x[0]), { v });
    this.dock('옮기기 전으로 되돌렸습니다');
  }

  facts(q) {
    const pick = this.store.pick(q.id);
    return { stack: this.stackOf(q.id), pick, right: pick === null ? null : pick === q.answer, at: stamp(this.store.when(q.id)) };
  }

  table() {
    this.rows.clear();
    const { exam } = this;
    const names = ['번호', '분류', '고른 답', exam.hasAttempt ? '시험 때 답' : null, '바꾼 때'].filter(Boolean);
    const head = el('thead', '', el('tr', '', ...names.map(n => { const th = el('th', '', n); th.scope = 'col'; return th; })));
    const groups = exam.subjects.map(s => {
      const title = el('th', '', s.name);
      title.colSpan = names.length;
      title.scope = 'rowgroup';
      return el('tbody', '', el('tr', 'group', title), ...exam.questions.filter(q => q.subject === s.id).map(q => this.row(q)));
    });
    $('table').replaceChildren(head, ...groups);
    exam.questions.forEach(q => this.fill(q.id));
    this.sum();
  }

  row(q) {
    const go = button('go', String(q.id), () => { this.box.close(); this.jump(q.id); });
    go.setAttribute('aria-label', `${q.id}번 카드 보기`);
    const stack = el('select', '', ...Object.entries(STACK).map(([k, v]) => { const o = el('option', '', v); o.value = k; return o; }));
    stack.setAttribute('aria-label', `${q.id}번 분류`);
    stack.onchange = () => this.store.set(q.id, { v: stack.value === 'left' ? null : stack.value });
    const pick = el('td', 'pick');
    const at = el('td', 'at');
    this.rows.set(q.id, { q, stack, pick, at });
    const exam = this.exam.hasAttempt ? el('td', `pick ${q.result}`, q.mine ? this.mark(q.mine, q.result === 'right') : '–') : null;
    return el('tr', '', el('td', '', go), el('td', '', stack), pick, exam, at);
  }

  mark(n, right) {
    const s = el('span', right ? 'yes' : 'no', `${CIRCLE[n - 1]} ${right ? '✓' : '✕'}`);
    s.setAttribute('role', 'img');
    s.setAttribute('aria-label', `${n}번, ${right ? '정답' : '오답'}`);
    return s;
  }

  fill(id) {
    const r = this.rows.get(id);
    if (!r) return;
    const f = this.facts(r.q);
    r.stack.value = f.stack;
    r.stack.className = f.stack;
    r.pick.replaceChildren(f.pick ? this.mark(f.pick, f.right) : '–');
    r.at.textContent = f.at ? f.at.slice(5) : '–';
  }

  sum() {
    const all = this.exam.questions.map(q => this.facts(q));
    const done = all.filter(f => f.pick !== null);
    $('sum').textContent = `고른 답 ${done.length}개, 정답 ${done.filter(f => f.right).length}개`;
  }

  csv() {
    const { exam } = this;
    const names = ['번호', '과목', '분류', '고른 답', '채점', ...(exam.hasAttempt ? ['시험 때 답', '시험 결과'] : []), '바꾼 때'];
    const lines = exam.questions.map(q => {
      const f = this.facts(q);
      return [q.id, q.subjectName, STACK[f.stack], f.pick ?? '', f.right === null ? '' : f.right ? '정답' : '오답',
        ...(exam.hasAttempt ? [q.mine ?? '', RESULT[q.result]] : []), f.at];
    });
    return [names, ...lines].map(l => l.map(cell).join(',')).join('\r\n');
  }

  async copy() {
    const text = this.csv();
    const ok = await navigator.clipboard?.writeText(text).then(() => true, () => false) ?? false;
    $('copied').textContent = ok || this.copyOld(text) ? `${this.exam.questions.length}문제를 복사했습니다` : '복사하지 못했습니다. 브라우저의 클립보드 권한을 확인하세요';
  }

  copyOld(text) {
    const area = el('textarea', 'ghost');
    area.value = text;
    area.readOnly = true;
    this.box.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    $('copy').focus();
    return ok;
  }
}
