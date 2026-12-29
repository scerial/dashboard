import { math, bare } from './math.js';

export const CIRCLE = ['①', '②', '③', '④', '⑤'];
export const RESULT = { wrong: '틀림', blank: '미응답', right: '맞힘' };

export const el = (tag, cls, ...kids) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...kids.filter(k => k !== null && k !== undefined));
  return node;
};

const plain = nodes => typeof nodes === 'string' ? bare(nodes)
  : nodes.map(n => typeof n === 'string' ? bare(n) : n.sub ?? n.sup ?? '').join('');
const pictures = nodes => typeof nodes === 'string' ? [] : nodes.filter(n => n.img);

const picture = (n, base, alt, cls) => {
  const img = el('img', cls);
  img.src = base + n.img;
  img.alt = alt;
  img.draggable = false;
  img.style.setProperty('--w', n.w);
  img.style.aspectRatio = `${n.w} / ${n.h}`;
  return img;
};

const inline = (nodes, base, alt = '수식 그림') => {
  if (typeof nodes === 'string') return math(nodes);
  return nodes.flatMap(n => {
    if (typeof n === 'string') return math(n);
    if (n.img) return picture(n, base, alt, 'inline');
    return n.sub ? el('sub', '', n.sub) : el('sup', '', n.sup);
  });
};

const drawing = (q, base) => q.figure.tex
  ? el('div', 'pic eqs', ...q.figure.tex.map(t => el('p', '', ...math(t))))
  : el('div', 'pic', picture(q.figure, base, `${q.id}번 문제 그림`));

const result = (q, guessed) => {
  if (q.result !== 'right') return el('span', `tag ${q.result}`, RESULT[q.result]);
  const b = el('button', `tag ${guessed ? 'guess' : 'right'}`, guessed ? '찍어서 맞힘' : RESULT.right);
  b.type = 'button';
  b.dataset.guess = '';
  b.setAttribute('aria-pressed', guessed);
  return b;
};

const head = (q, side, hasAttempt, guessed) => el('div', 'top',
  el('div', 'seg', el('i', side === 'front' ? 'on' : ''), el('i', side === 'back' ? 'on' : '')),
  el('div', 'id',
    el('b', '', `${q.id}번`),
    el('span', 'name', q.subjectName),
    hasAttempt ? result(q, guessed) : null));

const stem = (q, base) => el('div', 'stem',
  el('p', '', ...inline(q.stem, base)),
  q.condition ? el('p', 'cond', ...inline(q.condition, base)) : null);

const sign = (mark, label) => {
  const s = el('span', 'say', mark);
  s.setAttribute('role', 'img');
  s.setAttribute('aria-label', label);
  return s;
};

function front(q, base, picked, hasAttempt, guessed) {
  const lengths = q.choices.map(c => plain(c).length);
  const widest = Math.max(0, ...q.choices.flatMap(c => pictures(c).map(p => p.w)));
  const list = el('ol', Math.max(...lengths) < 11 && widest <= 105 ? 'two' : '');
  q.choices.forEach((c, i) => {
    const n = i + 1;
    const state = !picked ? '' : n === q.answer ? 'yes' : n === picked ? 'no' : 'off';
    const b = el('button', `choice ${state}`, el('span', 'no', CIRCLE[i]), el('span', 'txt', ...inline(c, base, `${n}번 보기 수식`)));
    b.type = 'button';
    b.dataset.pick = n;
    if (state === 'yes') b.append(sign('✓', '정답'));
    if (state === 'no') b.append(sign('✕', '내가 고른 오답'));
    list.append(el('li', '', b));
  });
  const known = Number.isFinite(q.rate);
  const meter = el('i');
  if (known) meter.style.width = `${q.rate}%`;
  const label = el('span', '', known ? `정답률 ${q.rate}%` : '\u00a0');
  if (!known) label.style.flex = '1';
  const redo = el('button', 'redo', '답 지우기');
  redo.type = 'button';
  redo.dataset.redo = '';
  const hero = el('div', `hero${q.figure ? ' figure' : ''}`, head(q, 'front', hasAttempt, guessed),
    q.figure ? drawing(q, base) : el('div', 'mid', stem(q, base)));
  const info = el('div', 'info', q.figure ? stem(q, base) : null, list,
    el('div', 'rate', label, known ? el('u', '', meter) : null, picked ? redo : null));
  return [hero, info];
}

function back(q, base, picked, hasAttempt, guessed) {
  const mine = !hasAttempt ? null
    : q.result === 'wrong' ? el('p', 'mine bad', `시험 때 내 답 ${CIRCLE[q.mine - 1]}`)
    : el('p', 'mine', q.result === 'right' ? '시험 때 맞힌 문제' : '시험 때 풀지 않은 문제');
  const hero = el('div', 'hero', head(q, 'back', hasAttempt, guessed),
    el('div', 'ans', el('p', 'k', '정답'),
      el('p', 'a', el('span', 'no', CIRCLE[q.answer - 1]), el('span', '', ...inline(q.choices[q.answer - 1], base, '정답 수식'))),
      mine,
      picked && picked !== q.answer ? el('p', 'mine bad', `방금 고른 답 ${CIRCLE[picked - 1]}`) : null));
  const exp = el('div', 'exp', ...q.explanations.map(e => el('section', '',
    el('h3', '', e.by === 'team' ? '해설팀 해설' : '이용자 해설'),
    ...e.body.map(lines => el('p', '', ...lines.flatMap((l, i) => i ? [el('br'), ...inline(l, base)] : inline(l, base)))))));
  exp.tabIndex = 0;
  exp.setAttribute('aria-label', '해설');
  return [hero, exp];
}

export function renderCard(q, { base, side, picked, hasAttempt, guessed }) {
  const card = el('article', `card ${side} s${(q.subject - 1) % 5 + 1}`);
  card.dataset.id = q.id;
  card.append(...(side === 'front' ? front : back)(q, base, picked, hasAttempt, guessed));
  card.append(el('span', 'stamp l', '다시'), el('span', 'stamp r', '알아요'), el('span', 'stamp u', '보면 알아요'));
  return card;
}

export function fitCard(card) {
  const w = card.clientWidth;
  const h = card.clientHeight;
  if (!w || !h) return;
  const wide = w > h * 1.15;
  const small = Math.min(w, h);
  const set = (k, v) => card.style.setProperty(k, v);
  card.classList.toggle('wide', wide);
  set('--p', `${Math.min(40, small * .06)}px`);
  set('--s', `${Math.max(13, Math.min(18, 9.5 + small * .0125))}px`);
  set('--k', Math.min(2.1, wide ? w / 480 : w / 295));
  set('--e', `${Math.min(22, wide ? 14 + h * .011 : 12.5 + w * .0145)}px`);
  const list = card.querySelector('ol');
  const max = Math.min(36, wide ? 9 + h * .0355 : 14 + w * .031);
  const min = Math.max(14, max * .5);
  const info = card.querySelector('.info');
  const squeezed = () => {
    if (!info) return false;
    const pad = parseFloat(getComputedStyle(info).paddingTop);
    return info.firstElementChild.offsetTop < info.offsetTop + pad - 1
      || info.lastElementChild.offsetTop + info.lastElementChild.offsetHeight > info.offsetTop + info.offsetHeight - pad + 1;
  };
  const over = () => [...card.querySelectorAll('.hero,.info')].some(e => e.scrollHeight > e.clientHeight + 1 || e.scrollWidth > e.clientWidth + 1)
    || card.scrollHeight > h + 1 || squeezed();
  const shrink = () => {
    let f = max;
    set('--f', `${f}px`);
    while (over() && f > min) set('--f', `${f -= .5}px`);
    return over();
  };
  card.classList.remove('tight');
  set('--hm', '44%');
  if (list) {
    if (shrink()) set('--hm', '34%');
    if (shrink() && !list.classList.contains('two')) {
      list.classList.add('two');
      shrink();
    }
  } else shrink();
  card.classList.toggle('tight', over());
  const exp = card.querySelector('.exp');
  card.classList.toggle('scroll', Boolean(exp) && exp.scrollHeight > exp.clientHeight + 1);
}
