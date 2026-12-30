const byName = (tags) =>
  [...tags].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));

// Choosing tags: what is available on the left, as an alphabetical tree, and what is
// selected on the right. Selecting a tag opens its sub-tags on the left. Selecting a
// sub-tag unselects the broader tag, which it implies, but the other sub-tags stay
// open: a book can be cozy fantasy and progression fantasy. Used for the filter,
// for a book's tags in the edit form, and on the page that adds books. That page and
// the library each have their own el() and knownTags, which this uses.
//
// change() gets the new list of selected tags; the caller keeps it and redraws.
//
// The filter also passes the list of excluded tags. Every available tag then has an
// "exclude" button at the right edge, and its arrow opens the sub-tags without
// selecting it, so that a sub-tag can be excluded on its own. change() gets the new
// list of excluded tags second.
function drawTagChooser(node, chosen, change, { counts = false, excluded = null } = {}) {
  const on = (id) => chosen.some((t) => t.id === id);
  const label = (tag) => (counts ? `${tag.name} (${tag.book_count})` : tag.name);

  const broaderThan = (id, found = new Set()) => {
    for (const parent of knownTags.find((t) => t.id === id)?.parent_ids ?? []) {
      if (!found.has(parent)) broaderThan(parent, found.add(parent));
    }
    return found;
  };

  // Excluding a tag excludes everything under it. No book can match both a tag and
  // the exclusion of that tag or a broader one, so the latest click removes the other.
  const add = (tag) => {
    const broader = broaderThan(tag.id);
    change([...chosen.filter((t) => !broader.has(t.id)), tag],
      excluded?.filter((t) => !broader.has(t.id)));
  };
  const exclude = (tag) => {
    const outside = (t) => !broaderThan(t.id).has(tag.id);
    change(chosen.filter(outside), [...excluded.filter(outside), tag]);
  };
  const remove = (tag) => change(chosen.filter((t) => t.id !== tag.id), excluded);
  const include = (tag) => change(chosen, excluded.filter((t) => t.id !== tag.id));

  // A tag is open while it, or anything under it, is selected, or by its arrow.
  // The arrows are kept on the node because every change redraws it. Fiction and
  // non-fiction start open, because most of the tags are under them.
  const opened = new Set(chosen.flatMap((t) => [t.id, ...broaderThan(t.id)]));
  if (knownTags.length) {
    node.openedTags ??= new Set(knownTags
      .filter((t) => ['fiction', 'non-fiction'].includes(t.name)).map((t) => t.id));
  }
  const byArrow = node.openedTags ?? new Set();
  const isOpen = (id) => opened.has(id) || (excluded && byArrow.has(id));
  const toggle = (tag) => {
    if (!byArrow.delete(tag.id)) byArrow.add(tag.id);
    drawTagChooser(node, chosen, change, { counts, excluded });
  };

  // knownTags is alphabetical, so every level of the tree is too.
  const branch = (tag, path) => {
    if (excluded?.some((t) => t.id === tag.id)) return [];
    const subTags = path.includes(tag.id) ? [] : knownTags.filter((t) => t.parent_ids.includes(tag.id));
    const below = isOpen(tag.id) ? subTags.flatMap((t) => branch(t, [...path, tag.id])) : [];
    // A selected tag has moved to the other side. Its name stays only to head the
    // sub-tags that are still available.
    if (on(tag.id) && !below.length) return [];
    const row = on(tag.id)
      ? el('span', { className: 'tag-row heading', textContent: tag.name })
      : el('button', {
        className: 'tag-row', type: 'button', textContent: label(tag), onclick: () => add(tag),
      });
    row.style.setProperty('--depth', path.length);
    if (!excluded) {
      if (subTags.length && !isOpen(tag.id)) row.classList.add('has-more');
      return [row, ...below];
    }
    if (!on(tag.id)) row.title = `Show books with the '${tag.name}' tag`;
    const arrow = subTags.length && !opened.has(tag.id) && el('button', {
      className: 'tag-arrow', type: 'button', textContent: isOpen(tag.id) ? '⌄' : '›',
      title: `${isOpen(tag.id) ? 'Hide' : 'Show'} the tags under ${tag.name}`,
      onclick: () => toggle(tag),
    });
    const not = !on(tag.id) && el('button', {
      className: 'tag-exclude', type: 'button', textContent: 'exclude',
      title: `Do NOT show books that have the '${tag.name}' tag`, onclick: () => exclude(tag),
    });
    return [el('div', { className: 'tag-item' }, row, arrow || null, not || null), ...below];
  };

  const picked = (name, onclick) => el('button', {
    className: 'tag-row selected', type: 'button', textContent: name,
    title: `Remove ${name}`, onclick,
  });
  const selected = [
    ...byName(chosen).map((tag) => picked(tag.name, () => remove(tag))),
    ...byName(excluded ?? []).map((tag) => picked(`exclude ${tag.name}`, () => include(tag))),
  ];

  const pane = (title, name, rows, none) => el('div', { className: 'tag-pane' },
    el('div', { className: 'f-label', textContent: title }),
    el('div', { className: `tag-list ${name}` },
      ...(rows.length ? rows : [el('span', { className: 'tag-row heading', textContent: none })])));

  const scrolled = node.querySelector('.available')?.scrollTop ?? 0;
  node.replaceChildren(
    pane('Available', 'available',
      knownTags.filter((t) => !t.parent_ids.length).flatMap((t) => branch(t, [])), 'No tags left'),
    pane('Selected', 'chosen', selected, 'None'),
  );
  node.querySelector('.available').scrollTop = scrolled;
}
