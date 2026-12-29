const read = key => {
  try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; }
};
const write = (key, value) => {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; }
};

const who = document.documentElement.dataset.profile;
const expire = res => {
  if (who && res.status === 401) location.replace(`/_gw/profiles?next=${encodeURIComponent(location.pathname)}`);
};

export class Store extends EventTarget {
  constructor(examId) {
    super();
    this.key = !who || who === 'main' ? `gichul-cards:${examId}` : `gichul-cards:${who}:${examId}`;
    this.examId = examId;
    this.marks = read(this.key);
    this.fresh = new Set(read(`${this.key}:fresh`).ids ?? Object.keys(this.marks).filter(id => this.marks[id].v));
    this.unsent = new Set();
    this.busy = new Set();
    this.mode = 'device';
    this.connect();
  }

  get(id) { return this.marks[id]?.v ?? null; }

  pick(id) { return this.marks[id]?.pick ?? null; }

  guessed(id) { return this.marks[id]?.guess ?? false; }

  when(id) { return this.marks[id]?.at ?? null; }

  shown(id) { return this.fresh.has(String(id)) ? null : this.pick(id); }

  hide(id, on = true) {
    this.fresh[on ? 'add' : 'delete'](String(id));
    write(`${this.key}:fresh`, { ids: [...this.fresh] });
  }

  set(ids, part) {
    const changed = [];
    for (const id of [ids].flat().map(String)) {
      const next = { v: this.get(id), pick: this.pick(id), guess: this.guessed(id), ...part };
      if (next.v === this.get(id) && next.pick === this.pick(id) && next.guess === this.guessed(id)) continue;
      this.marks[id] = { ...next, at: Math.max(Date.now(), (this.when(id) ?? 0) + 1) };
      this.unsent.add(id);
      changed.push(id);
    }
    if (!changed.length) return;
    write(this.key, this.marks);
    this.tell(changed, true);
    if (this.ready) for (const id of changed) this.send(id);
  }

  clear() { this.set(Object.keys(this.marks), { v: null, pick: null, guess: false }); }

  tell(ids, here) {
    this.dispatchEvent(new CustomEvent('change', { detail: { ids: ids.map(Number), here } }));
  }

  async connect() {
    if (window.claude?.use) return this.connectAccount(window.claude);
    const url = `api/marks/${this.examId}`;
    const sender = who ? { 'X-Profile': who } : {};
    this.put = async (id, mark) => {
      const res = await fetch(`${url}/${id}`, { method: 'PUT', headers: { 'Content-Type': 'application/json', ...sender }, body: JSON.stringify(mark) });
      expire(res);
      if (!res.ok) throw new Error(String(res.status));
    };
    const pull = async () => {
      if (this.closed || document.hidden) return;
      try {
        const res = await fetch(url, { cache: 'no-store', headers: sender });
        expire(res);
        if (res.ok) this.merge(Object.entries(await res.json()), true, 'server');
      } catch {
        return;
      }
    };
    this.pull = pull;
    document.addEventListener('visibilitychange', pull);
    this.stop = () => document.removeEventListener('visibilitychange', pull);
    await pull();
  }

  async connectAccount(claude) {
    const [db, user] = await Promise.all([claude.use('db'), claude.use('user')]);
    const uid = await user?.id();
    if (!db || !uid || this.closed) return;
    const col = db.collection(`data/users/${uid}/${this.examId}/marks`);
    this.put = (id, mark) => col.doc(`q${id}`).set({ ...mark });
    this.stop = col.onSnapshot(snap => this.merge(snap.docs.map(d => [d.id.slice(1), d.data()]), !snap.metadata.fromCache, 'account'), () => {
      this.ready = false;
      this.mode = 'device';
      this.dispatchEvent(new Event('mode'));
    });
  }

  merge(entries, sure, mode) {
    const changed = [];
    for (const [id, next] of entries) {
      if (next.at <= (this.when(id) ?? 0)) continue;
      const pick = next.pick ?? null;
      const guess = next.guess ?? false;
      const moved = this.get(id) !== next.v || this.pick(id) !== pick;
      if (moved) this.hide(id, Boolean(next.v));
      if (moved || this.guessed(id) !== guess) changed.push(id);
      this.marks[id] = { v: next.v, pick, guess, at: next.at };
      this.unsent.delete(id);
    }
    if (changed.length) write(this.key, this.marks);
    if (sure) {
      const there = new Map(entries);
      for (const [id, mark] of Object.entries(this.marks)) if (mark.at > (there.get(id)?.at ?? 0)) this.unsent.add(id);
      const first = !this.ready;
      this.ready = true;
      this.mode = mode;
      for (const id of this.unsent) this.send(id);
      if (first) this.dispatchEvent(new Event('mode'));
    }
    if (changed.length) this.tell(changed, false);
  }

  async send(id) {
    if (this.busy.has(id)) return;
    this.busy.add(id);
    let tries = 0;
    while (this.unsent.has(id) && !this.closed && tries < 3) {
      const sent = this.marks[id];
      try {
        await this.put(id, sent);
        if (this.marks[id] === sent) this.unsent.delete(id);
        tries = 0;
      } catch {
        tries++;
        await new Promise(r => setTimeout(r, 800 * tries + Math.random() * 400));
      }
    }
    this.busy.delete(id);
  }

  close() { this.closed = true; this.stop?.(); }
}
