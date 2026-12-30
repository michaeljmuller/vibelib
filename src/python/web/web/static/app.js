const PAGE = 60;

const els = {
  grid: document.getElementById('grid'),
  count: document.getElementById('count'),
  empty: document.getElementById('empty'),
  sentinel: document.getElementById('sentinel'),
  detail: document.getElementById('detail'),
  card: document.querySelector('.detail-card'),
  search: document.getElementById('search'),
  series: document.getElementById('series'),
  author: document.getElementById('author'),
  tagsToggle: document.getElementById('tags-toggle'),
  tagFilter: document.getElementById('tag-filter'),
  language: document.getElementById('language'),
  format: document.getElementById('format'),
  sort: document.getElementById('sort'),
  whoami: document.getElementById('whoami'),
  guests: document.getElementById('guests'),
  addBooks: document.getElementById('add-books'),
  editTags: document.getElementById('edit-tags'),
};

// `generation` counts reloads. Typing a search fires one per keystroke-pause,
// and each abandons whatever the last one asked for -- so a request has to be
// able to tell, when it finally lands, whether anyone still wants its answer.
const state = { offset: 0, total: 0, loading: false, done: false, generation: 0 };

// --- api --------------------------------------------------------------

// A session that expired while the tab sat open turns every request into a 401.
// Bounce to the login page rather than letting the UI quietly render nothing, and
// remember where we were so signing back in returns us here.
async function api(path, options) {
  const res = await fetch(path, options);
  if (res.status === 401) {
    const here = location.pathname + location.search + location.hash;
    location.assign(`/login?next=${encodeURIComponent(here)}`);
    return new Promise(() => {}); // never settles; the navigation is already underway
  }
  return res;
}

const getJSON = async (path) => (await api(path)).json();

// Set from /api/me. Courtesy only, exactly like the header links: every route
// behind this checks it server-side.
let isAdmin = false;

// A description whose height has not been measured yet; see renderDetail.
let pendingClamp = null;

// --- formatting -------------------------------------------------------

const LANGUAGES = {
  en: 'English', pt: 'Portuguese', 'pt-PT': 'Portuguese', 'pt-BR': 'Portuguese (Brazil)',
  es: 'Spanish', fr: 'French', de: 'German', it: 'Italian', nl: 'Dutch',
  ru: 'Russian', ja: 'Japanese', zh: 'Chinese', sv: 'Swedish', la: 'Latin',
};

const language = (code) => (code ? LANGUAGES[code] || code.toUpperCase() : null);
const year = (date) => (date ? date.slice(0, 4) : null);

// Books acquired after the old library stopped recording carry this sentinel
// instead of a real date. It is in the future, so it can never be a genuine
// acquisition — say so rather than showing a date that isn't true.
const UNKNOWN_ACQUISITION = '2027-01-01';
const acquired = (date) => {
  if (!date) return null;
  if (date === UNKNOWN_ACQUISITION) return 'Acquired: date unknown';
  return `Acquired ${date}`;
};

function duration(seconds) {
  if (!seconds) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m`;
}

function filesize(bytes) {
  if (!bytes) return null;
  const mb = bytes / 1048576;
  return mb < 1 ? `${Math.round(bytes / 1024)} KB` : `${mb.toFixed(1)} MB`;
}

function authorLine(book) {
  return book.authors.join(', ') || 'Unknown author';
}

function seriesLabel(book) {
  if (!book.series_name) return null;
  return book.series_position
    ? `${book.series_name} #${book.series_position}`
    : book.series_name;
}

// The version is only there to make the URL of a replaced cover a new one.
const thumbURL = (cover) => `/covers/${cover.type}/thumb/${cover.id}?v=${cover.version}`;

const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  for (const c of children) if (c != null) node.append(c);
  return node;
};

// --- tiles ------------------------------------------------------------

function tile(book, onClick) {
  const art = el('div', { className: 'art' });

  if (book.cover) {
    const img = el('img', {
      loading: 'lazy',
      alt: '',
      // The thumbnail, not the original: a tile is 140px wide and the originals
      // run to 1200x1920. The detail card still shows the full image.
      src: thumbURL(book.cover),
    });
    // The cover file can disappear from disk under us; fall back rather than
    // leaving a broken image.
    img.onerror = () => { img.remove(); art.prepend(fallback(book)); };
    art.append(img);
  } else {
    art.append(fallback(book));
  }

  const badges = el('div', { className: 'badges' });
  if (book.epub_id) badges.append(el('span', { className: 'badge', textContent: 'EPUB' }));
  if (book.m4b_id) badges.append(el('span', { className: 'badge', textContent: 'AUDIO' }));
  if (badges.children.length) art.append(badges);

  const node = el(
    'button',
    { className: 'tile', type: 'button' },
    art,
    el('div', { className: 't', textContent: book.title }),
    el('div', { className: 'a', textContent: authorLine(book) }),
  );
  node.onclick = () => onClick(book);
  return node;
}

const fallback = (book) =>
  el(
    'div',
    { className: 'fallback' },
    el('div', { className: 'ft', textContent: book.title }),
    el('div', { className: 'fa', textContent: authorLine(book) }),
  );

// --- browsing ---------------------------------------------------------

function query() {
  const p = new URLSearchParams({ limit: PAGE, offset: state.offset });
  const filters = {
    q: els.search.value.trim(),
    series_id: els.series.value,
    author_id: els.author.value,
    language: els.language.value,
    format: els.format.value,
    sort: els.sort.value,
  };
  for (const [k, v] of Object.entries(filters)) if (v) p.set(k, v);
  for (const tag of activeTags) p.append('tag_id', tag.id);
  for (const tag of excludedTags) p.append('exclude_tag_id', tag.id);
  return p;
}

// The tags being filtered on: books must have all the active ones and none of the
// excluded ones. The chooser is behind the Tags button; while it is
// closed, what is selected shows as chips.
let activeTags = [];
let excludedTags = [];
let tagListOpen = false;

function drawTagFilter() {
  els.tagsToggle.setAttribute('aria-expanded', tagListOpen);
  els.tagFilter.className = tagListOpen ? 'tag-chooser' : 'tag-line';
  if (tagListOpen) {
    drawTagChooser(els.tagFilter, activeTags, filterByTags, { counts: true, excluded: excludedTags });
    return;
  }
  const without = (tags, tag) => tags.filter((t) => t !== tag);
  const chip = (label, name, onclick) => el('span', { className: 'chip' }, label,
    el('button', { type: 'button', textContent: '×', title: `Remove ${name}`, onclick }));
  els.tagFilter.replaceChildren(
    ...activeTags.map((tag) => chip(tag.name, tag.name,
      () => filterByTags(without(activeTags, tag), excludedTags))),
    ...excludedTags.map((tag) => chip(`exclude ${tag.name}`, `exclude ${tag.name}`,
      () => filterByTags(activeTags, without(excludedTags, tag)))),
  );
}

function filterByTags(tags, excluded = []) {
  activeTags = tags;
  excludedTags = excluded;
  drawTagFilter();
  reload();
}

async function loadPage() {
  if (state.loading || state.done) return;
  state.loading = true;
  const generation = state.generation;

  const { total, items } = await getJSON(`/api/books?${query()}`);

  // A reload happened while this was in flight. Its results answer a question
  // nobody is asking any more, and the grid it would append them to has been
  // emptied and refilled by someone else -- so appending now shows the same
  // book twice under a count that says one. Drop them, and do not touch
  // state: the newer load owns it.
  if (generation !== state.generation) return;

  state.total = total;
  state.offset += items.length;
  state.done = state.offset >= total || items.length === 0;

  for (const book of items) els.grid.append(tile(book, (b) => open(b.id)));

  els.count.textContent = total
    ? `${total.toLocaleString()} book${total === 1 ? '' : 's'}`
    : '';
  els.empty.hidden = total > 0;
  state.loading = false;

  // A short page may not push the sentinel out of view; keep filling.
  if (!state.done && els.sentinel.getBoundingClientRect().top < window.innerHeight) {
    loadPage();
  }
}

function reload() {
  state.generation++;
  state.offset = 0;
  state.done = false;
  // Deliberately cleared even though a request may still be running: a reload
  // must be able to start one immediately. What keeps that safe is the
  // generation check in loadPage, not this flag.
  state.loading = false;
  els.grid.replaceChildren();
  loadPage();
}

// --- detail -----------------------------------------------------------

// epub descriptions carry publisher HTML. Keep the block structure, drop
// everything that could execute or restyle the page.
const ALLOWED = new Set(['P', 'BR', 'B', 'STRONG', 'I', 'EM', 'UL', 'OL', 'LI', 'H3', 'BLOCKQUOTE']);

function sanitize(html) {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const walk = (node) => {
    for (const child of [...node.children]) {
      walk(child);
      if (ALLOWED.has(child.tagName)) {
        for (const attr of [...child.attributes]) child.removeAttribute(attr.name);
      } else {
        child.replaceWith(...child.childNodes);
      }
    }
  };
  walk(doc.body);
  return doc.body.innerHTML;
}

function editionButton(edition, type) {
  const detail =
    type === 'epub'
      ? [filesize(edition.size)].filter(Boolean).join(' · ')
      : [duration(edition.duration_s), edition.narrators.length ? `read by ${edition.narrators.join(', ')}` : null, filesize(edition.size)]
          .filter(Boolean)
          .join(' · ');

  return el(
    'a',
    { className: 'dl', href: `/download/${type}/${edition.id}` },
    el('span', { textContent: type === 'epub' ? 'Download ebook' : 'Download audiobook' }),
    detail ? el('small', { textContent: detail }) : null,
  );
}

// --- the edit form (admin) --------------------------------------------
//
// The plain way to change a book: the fields as they are stored, edited
// directly. No model, no proposal, no accept step -- the form shows what is
// stored and stores what the form shows.
//
// The raw epub/m4b rows are deliberately absent: they record what the file
// itself said, and rewriting them would falsify the record rather than correct
// the catalog. What belongs to each file and IS curated -- its acquisition
// date -- is here. So is its cover, which replaces the picture the library shows.

// Filled by loadFilters(), which the page already calls for the filter bars.
let knownAuthors = [];
let knownSeries = [];
let knownTags = [];

function field(label, control, hint) {
  return el('label', { className: 'f' },
    el('span', { className: 'f-label', textContent: label }),
    control,
    hint ? el('span', { className: 'f-hint', textContent: hint }) : null);
}

// A text input backed by a <datalist>: type freely, or pick something that
// exists. Returns {input, resolve} where resolve() maps what was typed back to
// an id when it names something we already have, and to a bare name when it
// does not -- which is how the same box both picks and creates.
function picker(value, options, listId) {
  const input = el('input', { type: 'text', className: 'f-input', value: value || '' });
  input.setAttribute('list', listId);
  const resolve = () => {
    const typed = input.value.trim();
    if (!typed) return null;
    const hit = options.find((o) => o.name.toLowerCase() === typed.toLowerCase());
    return hit ? { id: hit.id } : { name: typed };
  };
  return { input, resolve };
}

function authorsField(book) {
  const rows = el('div', { className: 'f-authors' });

  const addRow = (name) => {
    const p = picker(name, knownAuthors, 'people-list');
    const remove = el('button', {
      className: 'ghost f-remove', type: 'button', textContent: '×',
      title: 'Remove this author',
    });
    const row = el('div', { className: 'f-author' }, p.input, remove);
    row.resolve = p.resolve;
    remove.onclick = () => row.remove();
    rows.append(row);
    return row;
  };

  (book.authors.length ? book.authors : ['']).forEach(addRow);

  const add = el('button', {
    className: 'ghost f-add', type: 'button', textContent: '+ Add author',
  });
  add.onclick = () => addRow('').querySelector('input').focus();

  return {
    node: el('div', {}, rows, add),
    // Order is the order of the rows, which is the order they are credited in.
    resolve: () => [...rows.children].map((r) => r.resolve()).filter(Boolean),
  };
}

// The cover goes on the file whose cover the library shows: the first ebook, or the
// audiobook when there is no ebook. Like the rest of the form, it waits for Save.
function coverField(book) {
  const [type, id] = book.epub_id ? ['epub', book.epub_id] : ['m4b', book.m4b_id];
  if (!id) return null;

  const input = el('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp', hidden: true });
  const preview = el('img', { className: 'f-cover', alt: 'The new cover', hidden: true });
  const name = el('span', { className: 'f-hint' });
  let restoring = false;
  const choose = el('button', {
    className: 'ghost', type: 'button', textContent: book.cover ? 'Replace cover' : 'Add cover',
  });
  choose.onclick = () => input.click();
  input.onchange = () => {
    const file = input.files[0];
    URL.revokeObjectURL(preview.src);
    preview.hidden = !file;
    if (file) preview.src = URL.createObjectURL(file);
    name.textContent = file ? `${file.name}, not saved yet` : '';
    restoring = false;
  };
  // The cover on show, which is the audiobook's when the ebook has none.
  const restore = book.cover?.has_original ? el('button', {
    className: 'ghost', type: 'button', textContent: 'Restore original',
    title: 'Go back to the cover that came with the book',
  }) : null;
  if (restore) {
    restore.onclick = () => {
      input.value = '';
      input.onchange();
      restoring = true;
      name.textContent = 'Original cover, not saved yet';
    };
  }
  const path = (t, i) => `/api/admin/assets/${t}/${i}/cover`;
  return {
    node: el('div', { className: 'f-cover-row' }, preview, choose, restore, name, input),
    // The request that saves what was chosen, or null when nothing was.
    save: () => {
      if (restoring) return api(`${path(book.cover.type, book.cover.id)}/restore`, { method: 'POST' });
      if (!input.files[0]) return null;
      const body = new FormData();
      body.append('file', input.files[0]);
      return api(path(type, id), { method: 'PUT', body });
    },
  };
}

function editPanel(book, done) {
  const title = el('input', { type: 'text', className: 'f-input', value: book.title });
  const authors = authorsField(book);
  const series = picker(book.series_name, knownSeries, 'series-list');
  const position = el('input', {
    type: 'number', className: 'f-input f-narrow', min: 0, step: 1,
    value: book.series_position ?? '',
  });
  const published = el('input', {
    type: 'date', className: 'f-input', value: book.publication_date || '',
  });
  const lang = el('input', { type: 'text', className: 'f-input f-narrow', value: book.language || '' });
  lang.setAttribute('list', 'language-list');

  let tags = book.tags;
  const tagsNode = el('div', { className: 'tag-chooser' });
  const setTags = (chosen) => {
    tags = chosen;
    drawTagChooser(tagsNode, tags, setTags);
  };
  setTags(tags);

  // One per file, because that is how the date is stored and what it means:
  // the "Acquired" line on the card is the earliest across a book's files, and
  // for about one book in nine the ebook and the audiobook genuinely differ.
  const assets = [
    ...book.epubs.map((e) => ({ type: 'epub', label: 'Ebook', edition: e })),
    ...book.m4bs.map((m) => ({ type: 'm4b', label: 'Audiobook', edition: m })),
  ].map((a) => ({
    ...a,
    input: el('input', { type: 'date', className: 'f-input', value: a.edition.acquired_on || '' }),
  }));

  const cover = coverField(book);

  const msg = el('p', { className: 'form-msg', hidden: true });
  const say = (text, bad = false) => {
    msg.textContent = text || '';
    msg.hidden = !text;
    msg.classList.toggle('bad', bad);
  };

  const save = el('button', { className: 'primary', type: 'button', textContent: 'Save' });
  const cancel = el('button', { className: 'ghost', type: 'button', textContent: 'Cancel' });
  cancel.onclick = done;

  save.onclick = async () => {
    if (!title.value.trim()) {
      say('A book needs a title.', true);
      return title.focus();
    }
    save.disabled = true;
    cancel.disabled = true;
    say('Saving…');
    try {
      const res = await api(`/api/admin/books/${book.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: title.value.trim(),
          authors: authors.resolve(),
          series: series.resolve(),
          // Empty means empty: the form submits the whole record, so
          // clearing a box clears the column.
          series_position: position.value === '' ? null : Number(position.value),
          publication_date: published.value || null,
          language: lang.value.trim() || null,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        say(err.detail || 'That did not save.', true);
        save.disabled = false;
        cancel.disabled = false;
        return;
      }

      // Only the dates that actually moved, so an untouched form is one request.
      for (const a of assets) {
        if (!a.input.value || a.input.value === (a.edition.acquired_on || '')) continue;
        await api(`/api/admin/assets/${a.type}/${a.edition.id}/acquired-on`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ acquired_on: a.input.value }),
        });
      }

      const ids = (list) => list.map((t) => t.id).sort();
      if (ids(tags).join() !== ids(book.tags).join()) {
        const saved = await api(`/api/admin/books/${book.id}/tags`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tag_ids: ids(tags) }),
        });
        if (!saved.ok) {
          const err = await saved.json().catch(() => ({}));
          say(`The tags did not save: ${err.detail || saved.status}`, true);
          save.disabled = false;
          cancel.disabled = false;
          return;
        }
        loadTags();
      }

      const coverSaved = await cover?.save();
      if (coverSaved && !coverSaved.ok) {
        const err = await coverSaved.json().catch(() => ({}));
        say(`The cover did not save: ${err.detail || coverSaved.status}`, true);
        save.disabled = false;
        cancel.disabled = false;
        return;
      }

      await open(book.id);  // re-read: series, credits and the strip all move
      reload();
    } catch {
      say('The server could not be reached.', true);
      save.disabled = false;
      cancel.disabled = false;
    }
  };

  return el('div', { className: 'edit-form' },
    field('Title', title),
    field('Authors', authors.node),
    el('div', { className: 'f-pair' },
      field('Series', series.input),
      field('Position', position, 'blank = unnumbered')),
    el('div', { className: 'f-pair' },
      field('Publication date', published),
      field('Language', lang, 'e.g. en, pt-PT')),
    // Not field(): that is a <label>, and a click anywhere in one would press
    // the first chip's remove button.
    el('div', { className: 'f' },
      el('span', { className: 'f-label', textContent: 'Tags' }), tagsNode),
    cover && el('div', { className: 'f' },
      el('span', { className: 'f-label', textContent: 'Cover' }), cover.node),
    ...assets.map((a) => field(`Acquired · ${a.label}`, a.input)),
    msg,
    el('div', { className: 'form-actions' }, save, cancel));
}

// Admin-only: the one way to change what the catalog records about a book.
// The button sits with the downloads, because it is the same kind of thing --
// something you do to this book -- and it was not worth a titled section and a
// rule of its own. The form opens directly beneath them, so what you clicked
// and what it did stay next to each other.
function editButton(book, slot) {
  const opener = el('button', {
    className: 'ghost edit-open', type: 'button', textContent: 'Edit',
    title: 'Change what the catalog records about this book',
  });
  opener.onclick = () => {
    opener.disabled = true;
    slot.replaceChildren(editPanel(book, () => {
      slot.replaceChildren();
      opener.disabled = false;
      opener.focus();
    }));
    slot.querySelector('input').focus();
  };
  return opener;
}


function renderDetail(book) {
  const art = el('div', { className: 'art' });
  if (book.cover) {
    // Also the thumbnail: .detail-cover is 180px wide (132 on a phone), so the
    // 400px copy is oversized for it already -- and it is the file the grid has
    // just cached, which is why the card's cover appears the moment it opens.
    art.append(el('img', { alt: '', src: thumbURL(book.cover) }));
  } else {
    art.append(fallback(book));
  }

  const close = el('button', { className: 'close', type: 'button', textContent: '×', title: 'Close' });
  close.onclick = closeDetail;

  const by = el('p', { className: 'by' });
  book.authors.forEach((name, i) => {
    if (i) by.append(', ');
    by.append(name);
  });
  if (!book.authors.length) by.textContent = 'Unknown author';

  const meta = el('div', { className: 'detail-meta' }, el('h1', { textContent: book.title }), by);

  if (book.series_name) {
    const link = el('a', { href: '#', textContent: seriesLabel(book) });
    link.onclick = (e) => {
      e.preventDefault();
      closeDetail();
      els.series.value = book.series_id;
      els.sort.value = 'series';
      reload();
    };
    meta.append(el('p', { className: 'series-line' }, link));
  }

  const facts = [
    year(book.publication_date),
    language(book.language),
    acquired(book.acquired_on),
  ].filter(Boolean);
  if (facts.length) meta.append(el('p', { className: 'facts', textContent: facts.join(' · ') }));

  if (book.tags.length) {
    // The broader tags that follow from the chosen ones are tags of the book like any
    // other; only the edit form tells them apart.
    const all = byName([...book.tags, ...book.inherited_tags]);
    const chip = (tag) => {
      const node = el('button', { className: 'chip', type: 'button', textContent: tag.name });
      node.onclick = () => {
        closeDetail();
        filterByTags([tag]);
      };
      return node;
    };
    meta.append(el('div', { className: 'tag-line' }, ...all.map(chip)));
  }

  const downloads = el('div', { className: 'downloads' });
  for (const e of book.epubs) downloads.append(editionButton(e, 'epub'));
  for (const m of book.m4bs) downloads.append(editionButton(m, 'm4b'));
  meta.append(downloads);

  // Empty until Edit is clicked, and empty again when it is closed: an admin
  // control that costs nothing when unused.
  if (isAdmin) {
    const slot = el('div', { className: 'edit-slot' });
    downloads.append(editButton(book, slot));
    meta.append(slot);
  }

  const card = el('div', {}, close, el('div', { className: 'detail-top' },
    el('div', { className: 'detail-cover' }, art), meta));

  if (book.description) {
    const desc = el('div', { className: 'desc clamped' });
    desc.innerHTML = sanitize(book.description);
    card.append(desc);
    // Whether it needs the toggle at all can only be measured once it is in the
    // document and laid out, so the button is added after the card is placed --
    // see below. Most descriptions are a paragraph and get no button.
    pendingClamp = desc;
  }

  if (book.siblings.length > 1) {
    const strip = el('div', { className: 'strip' });
    for (const sib of book.siblings) {
      const t = tile(sib, (b) => open(b.id));
      if (sib.id === book.id) t.classList.add('current');
      strip.append(t);
    }
    card.append(
      el('div', { className: 'siblings' },
        el('h2', { textContent: book.series_name }), strip),
    );
  }

  els.card.replaceChildren(...card.childNodes);
  els.card.scrollTop = 0;
  els.detail.hidden = false;
  close.focus();

  // Only now is there a layout to measure. A description that fits its clamp
  // needs no toggle and keeps the class off, so nothing about a short one
  // changes; a long one gets the button and the fade.
  if (pendingClamp) {
    const desc = pendingClamp;
    pendingClamp = null;
    if (desc.scrollHeight <= desc.clientHeight + 1) {
      desc.classList.remove('clamped');
    } else {
      const more = el('button', { className: 'desc-more', type: 'button', textContent: 'More…' });
      more.onclick = () => {
        const open = desc.classList.toggle('clamped');
        more.textContent = open ? 'More…' : 'Less';
      };
      desc.after(more);
    }
  }
}

async function open(id) {
  if (location.hash !== `#book/${id}`) history.pushState(null, '', `#book/${id}`);
  const res = await api(`/api/books/${id}`);
  if (res.ok) renderDetail(await res.json());
}

function closeDetail() {
  els.detail.hidden = true;
  els.card.replaceChildren();
  if (location.hash.startsWith('#book/')) history.pushState(null, '', location.pathname);
}

// --- wiring -----------------------------------------------------------

async function loadFilters() {
  const [series, authors, languages] = await Promise.all(
    ['/api/series', '/api/authors', '/api/languages'].map(getJSON),
  );
  for (const s of series) {
    els.series.append(el('option', { value: s.id, textContent: `${s.name} (${s.book_count})` }));
  }
  for (const a of authors) {
    els.author.append(el('option', { value: a.id, textContent: `${a.name} (${a.book_count})` }));
  }
  for (const l of languages) {
    els.language.append(el('option', { value: l.language, textContent: language(l.language) }));
  }

  // The same two lists back the edit form's pickers. Small enough to hand the
  // browser whole -- a few hundred names -- so picking costs no request.
  knownAuthors = authors;
  knownSeries = series;
  document.getElementById('people-list').replaceChildren(
    ...authors.map((a) => el('option', { value: a.name })),
  );
  document.getElementById('series-list').replaceChildren(
    ...series.map((s) => el('option', { value: s.name })),
  );
  document.getElementById('language-list').replaceChildren(
    ...languages.map((l) => el('option', { value: l.language })),
  );
}

// Apart from the rest because it runs again after a book's tags are edited, which
// changes the counts.
async function loadTags() {
  knownTags = await getJSON('/api/tags');
  drawTagFilter();
}

let debounce;
els.search.oninput = () => {
  clearTimeout(debounce);
  debounce = setTimeout(reload, 250);
};
for (const id of ['series', 'author', 'language', 'format', 'sort']) els[id].onchange = reload;

els.tagsToggle.onclick = () => {
  tagListOpen = !tagListOpen;
  drawTagFilter();
};

document.querySelector('.brand').onclick = (e) => {
  e.preventDefault();
  els.search.value = '';
  for (const id of ['series', 'author', 'language', 'format']) els[id].value = '';
  els.sort.value = 'acquired';
  tagListOpen = false;
  filterByTags([]);  // reloads
};

document.querySelector('.detail-backdrop').onclick = closeDetail;
document.onkeydown = (e) => {
  if (e.key === 'Escape' && !els.detail.hidden) closeDetail();
};

// Back/forward between the grid and an open book.
window.onpopstate = () => {
  const m = location.hash.match(/^#book\/(\d+)$/);
  if (m) open(Number(m[1]));
  else if (!els.detail.hidden) { els.detail.hidden = true; els.card.replaceChildren(); }
};

new IntersectionObserver((entries) => {
  if (entries[0].isIntersecting) loadPage();
}, { rootMargin: '600px' }).observe(els.sentinel);

async function loadAccount() {
  const { name, is_admin } = await getJSON('/api/me');
  els.whoami.textContent = name;
  isAdmin = is_admin;
  // Courtesy, not security: /admin, /ingest and every route behind them check
  // this server-side. Hiding the links just keeps them out of the way of people
  // they would only refuse.
  els.guests.hidden = !is_admin;
  els.addBooks.hidden = !is_admin;
  els.editTags.hidden = !is_admin;
}

const account = loadAccount();
loadFilters();
loadTags();
loadPage();
// Deep link waits on the account: whether the card gets its admin controls is
// decided while it renders, and rendering first would silently omit them.
const deepLink = location.hash.match(/^#book\/(\d+)$/);
if (deepLink) account.then(() => open(Number(deepLink[1])));
