// Elements whose words follow the language. A child or an attribute given as a function is asked for its
// text now and again after each change of language (reword), so nothing the reader typed or opened is
// lost by it. Text only ever reaches the page as text.

export function h(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (typeof v === "function") bind(e, k, v);
    else put(e, k, v);
  }
  add(e, children);
  return e;
}

function put(e, name, v) {
  if (name === "text") { if (e.textContent !== v) e.textContent = v; }
  else if (v === true) e.setAttribute(name, "");
  else if (v === false || v == null) e.removeAttribute(name);
  else e.setAttribute(name, String(v));
}

function bind(e, name, words) {
  (e.words ??= {})[name] = words;
  e.dataset.w = "";
  put(e, name, words());
}

function add(e, children) {
  for (const c of children.flat()) {
    if (c == null) continue;
    if (typeof c !== "function") e.append(c);
    else if (children.flat().length === 1) bind(e, "text", c);
    else { const s = document.createElement("span"); bind(s, "text", c); e.append(s); }
  }
}

export function fill(e, ...children) {
  delete e.words?.text;
  e.replaceChildren();
  add(e, children);
}

// The words of `root` and everything in it, said again.
export function reword(root = document) {
  const all = [...root.querySelectorAll("[data-w]")];
  if (root.words) all.push(root);
  for (const e of all) for (const [name, words] of Object.entries(e.words)) put(e, name, words());
}
