const els = {
  add: document.getElementById('add'),
  rows: document.getElementById('rows'),
  msg: document.getElementById('msg'),
  empty: document.getElementById('empty'),
};

let tags = [];
let editing = null;  // the key of the row that is a form; see treeRows

const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
};

function say(text, bad = false) {
  els.msg.textContent = text;
  els.msg.classList.toggle('bad', bad);
  els.msg.hidden = !text;
}

const byId = (id) => tags.find((t) => t.id === id);

// Returns the parsed answer, or null after showing what went wrong.
async function send(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body),
    });
  } catch {
    say('The server could not be reached.', true);
    return null;
  }
  if (res.status === 401) {
    location.assign('/login?next=/tags');
    return null;
  }
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({}));
    say(typeof detail === 'string' ? detail : 'That did not save.', true);
    return null;
  }
  return res.status === 204 ? {} : res.json();
}

// The parents being edited: a chip for each, and a menu that adds one. Both lists
// hold {id, name}; ids() is what is chosen now.
function tagPicker(chosen, options, prompt) {
  const picked = new Map(chosen.map((t) => [t.id, t]));
  const node = document.createElement('div');
  node.className = 'tag-picker';

  const draw = () => {
    const chips = [...picked.values()].map((tag) => {
      const chip = document.createElement('span');
      chip.className = 'chip';
      const remove = document.createElement('button');
      Object.assign(remove, { type: 'button', textContent: '×', title: `Remove ${tag.name}` });
      remove.onclick = () => {
        picked.delete(tag.id);
        draw();
      };
      chip.append(tag.name, remove);
      return chip;
    });

    const menu = document.createElement('select');
    menu.className = 'f-input';
    menu.setAttribute('aria-label', prompt);
    menu.append(new Option(prompt, ''));
    for (const tag of options) if (!picked.has(tag.id)) menu.append(new Option(tag.name, tag.id));
    menu.onchange = () => {
      const tag = options.find((t) => t.id === Number(menu.value));
      picked.set(tag.id, tag);
      draw();
      node.querySelector('select').focus();
    };
    node.replaceChildren(...chips, menu);
  };

  draw();
  return { node, ids: () => [...picked.keys()] };
}

// The name box and the parents, for a new tag and for an existing one.
function fields(tag) {
  const name = el('input', {
    type: 'text', className: 'f-input', value: tag ? tag.name : '',
    placeholder: 'tag name', required: true, autocomplete: 'off',
  });
  const parents = tagPicker(
    tag ? tag.parent_ids.map(byId) : [],
    tags.filter((t) => !tag || t.id !== tag.id),
    'Under…',
  );
  return { name, parents, value: () => ({ name: name.value, parent_ids: parents.ids() }) };
}

function drawAdd() {
  const f = fields(null);
  els.add.replaceChildren(f.name, f.parents.node,
    el('button', { className: 'primary', type: 'submit', textContent: 'Add tag' }));
  els.add.onsubmit = async (e) => {
    e.preventDefault();
    const saved = await send('POST', '/api/admin/tags', f.value());
    if (!saved) return;
    say(`Added “${saved.name}”.`);
    await load();
    drawAdd();
    els.add.querySelector('input').focus();
  };
}

function editRow(tag) {
  const f = fields(tag);
  const form = el('form', { className: 'tag-form' }, f.name, f.parents.node,
    el('button', { className: 'primary', type: 'submit', textContent: 'Save' }),
    el('button', {
      className: 'ghost', type: 'button', textContent: 'Cancel',
      onclick: () => { editing = null; draw(); },
    }));
  form.onsubmit = async (e) => {
    e.preventDefault();
    const saved = await send('PUT', `/api/admin/tags/${tag.id}`, f.value());
    if (!saved) return;
    say(`Saved “${saved.name}”.`);
    editing = null;
    await load();
    drawAdd();
  };
  return el('tr', {}, el('td', { colSpan: 3 }, form));
}

// The tags as a tree, one entry per row: each tag follows its parent, one level
// deeper. A tag with two parents is under both, so a row is identified by its
// path from the top and not by its tag.
function treeRows() {
  const rows = [];
  const visit = (tag, parent, path) => {
    if (path.includes(tag.id)) return;  // the server refuses loops; do not hang on one
    const here = [...path, tag.id];
    rows.push({ tag, parent, depth: path.length, key: here.join('/') });
    for (const t of tags) if (t.parent_ids.includes(tag.id)) visit(t, tag, here);
  };
  for (const t of tags) if (!t.parent_ids.length) visit(t, null, []);
  return rows;
}

function row({ tag, parent, depth, key }) {
  if (key === editing) return editRow(tag);
  const others = tag.parent_ids.filter((id) => id !== parent?.id).map((id) => byId(id).name);
  const name = el('td', { className: depth ? 'tag-name nested' : 'tag-name' }, tag.name,
    others.length
      ? el('span', { className: 'also', textContent: `also under ${others.join(', ')}` })
      : null);
  name.style.setProperty('--depth', depth);
  return el('tr', {},
    name,
    el('td', { className: 'dim', textContent: tag.book_count }),
    el('td', {},
      el('button', { className: 'revoke', textContent: 'Edit', onclick: () => { editing = key; draw(); } }),
      ' ',
      el('button', { className: 'revoke', textContent: 'Delete', onclick: () => remove(tag) })));
}

async function remove(tag) {
  const books = tag.direct_count === 1 ? '1 book has it.' : `${tag.direct_count} books have it.`;
  const under = tags.filter((t) => t.parent_ids.includes(tag.id)).map((t) => t.name);
  const kept = under.length ? `\n\nThese tags stay, but are no longer under it: ${under.join(', ')}.` : '';
  if (!confirm(`Delete the tag “${tag.name}”?\n\n${books}${kept}`)) return;
  if (!(await send('DELETE', `/api/admin/tags/${tag.id}`))) return;
  say(`Deleted “${tag.name}”.`);
  await load();
  drawAdd();
}

function draw() {
  els.rows.replaceChildren(...treeRows().map(row));
  els.empty.hidden = tags.length > 0;
}

async function load() {
  const found = await send('GET', '/api/tags');
  if (!found) return;
  tags = found;
  draw();
}

load().then(drawAdd);
