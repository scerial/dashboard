import { el } from './card.js';

const MARK = { again: '다시 볼 문제', cue: '보면 아는 문제', known: '아는 문제' };
const calm = matchMedia('(prefers-reduced-motion:reduce)');

export class Strip {
  constructor(box, go) {
    this.box = box;
    this.go = go;
    this.key = '';
    this.at = -1;
    this.held = false;
    const hold = () => { this.held = true; };
    for (const type of ['pointerdown', 'touchstart', 'touchmove']) box.addEventListener(type, hold, { passive: true });
    box.addEventListener('wheel', e => {
      hold();
      if (this.tall || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      e.preventDefault();
      box.scrollLeft += e.deltaY;
    }, { passive: false });
    box.addEventListener('scroll', () => this.scrub(), { passive: true });
    box.addEventListener('click', e => {
      const frame = e.target.closest('.frame');
      if (frame) this.go([...box.children].indexOf(frame), false);
    });
  }

  get tall() { return getComputedStyle(this.box).flexDirection === 'column'; }

  spot(i) {
    const f = this.box.children[i];
    return this.tall ? f.offsetTop + f.offsetHeight / 2 - this.box.clientHeight / 2 : f.offsetLeft + f.offsetWidth / 2 - this.box.clientWidth / 2;
  }

  scrub() {
    if (!this.held || this.box.hidden) return;
    clearTimeout(this.rest);
    this.rest = setTimeout(() => { this.held = false; }, 220);
    cancelAnimationFrame(this.wait);
    this.wait = requestAnimationFrame(() => {
      const n = this.box.children.length;
      if (!this.held || !n) return;
      const step = n > 1 ? this.spot(1) - this.spot(0) : 1;
      const i = Math.min(n - 1, Math.max(0, Math.round(((this.tall ? this.box.scrollTop : this.box.scrollLeft) - this.spot(0)) / step)));
      if (i !== this.at) this.go(i, true);
    });
  }

  show(list, at, { base, mark, scrub }) {
    const key = base + list.map(q => q.id).join();
    const fresh = key !== this.key;
    if (fresh) {
      this.key = key;
      this.at = -1;
      this.box.replaceChildren(...list.map(q => this.frame(q, base)));
    }
    list.forEach((q, i) => this.paint(this.box.children[i], q, mark(q.id)));
    const was = this.box.children[this.at];
    const now = this.box.children[at];
    if (was !== now) {
      was?.classList.remove('here');
      was?.removeAttribute('aria-current');
      if (was) was.tabIndex = -1;
      now.classList.add('here');
      now.setAttribute('aria-current', 'true');
      now.tabIndex = 0;
    }
    this.at = at;
    if (!scrub) this.center(fresh || this.jumped);
    this.jumped = false;
  }

  center(now) {
    this.held = false;
    cancelAnimationFrame(this.wait);
    const to = this.spot(this.at);
    this.box.scrollTo({ [this.tall ? 'top' : 'left']: to, behavior: now || calm.matches ? 'instant' : 'smooth' });
  }

  frame(q, base) {
    const b = el('button', '', el('b', '', String(q.id)));
    b.type = 'button';
    b.tabIndex = -1;
    if (q.figure?.img) {
      const img = el('img');
      img.src = base + q.figure.img;
      img.alt = '';
      img.loading = 'lazy';
      img.draggable = false;
      b.append(img);
    } else b.append(el('i'));
    return b;
  }

  paint(b, q, mark) {
    b.className = `frame s${(q.subject - 1) % 5 + 1} ${mark ?? ''}${b.classList.contains('here') ? ' here' : ''}`;
    b.setAttribute('aria-label', `${q.id}번${mark ? `, ${MARK[mark]}` : ''}`);
  }
}
