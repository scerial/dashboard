const ONE = /^\$[^$]*\$$/;
const FACES = ['KaTeX_Main', 'italic KaTeX_Math', 'KaTeX_Size1', 'KaTeX_Size2', 'KaTeX_Size3', 'KaTeX_Size4'];

for (const face of FACES) document.fonts?.load(face.replace(/(\S+)$/, '16px $1')).catch(() => {});

const formula = (tex, display) => {
  const span = document.createElement('span');
  span.className = 'tex';
  if (window.katex) window.katex.render(display ? `\\displaystyle ${tex}` : tex, span, { throwOnError: false });
  else span.textContent = tex;
  return span;
};

export const math = text => text.split(/(\$[^$]*\$)/).filter(Boolean)
  .map(part => ONE.test(part) ? formula(part.slice(1, -1), ONE.test(text)) : part);

export const bare = text => text.replace(/\$([^$]*)\$/g, (_, tex) => {
  let s = tex.replace(/\\(mathrm|text)\b/g, '').replace(/\\(left|right|[,;!])/g, '').replace(/\\(?!d?frac)[a-zA-Z]+/g, 'x');
  for (let before = ''; before !== s;) {
    before = s;
    s = s.replace(/\\d?frac\{([^{}]*)\}\{([^{}]*)\}/g, (m, a, b) => a.length > b.length ? a : b)
      .replace(/(^|[^}c])\{([^{}]*)\}/g, '$1$2');
  }
  return s.replace(/[\s_^{}]/g, '');
});
