// The event map (reports/event-map.html): draws every event the filters pick, at its coordinates or its
// area, lists them under the map, and keeps the filters in the page's address so a view can be shared.
// main.lib.event_map gives the figures, and js/event-map-logic.js decides what they mean: which events are
// picked, whom a name names, which events share a mark. This file draws that and reads the controls.
(function () {
'use strict';

const { WHERE_NAMES, fmt, placeLabel } = EventMapLogic;
const DATA = JSON.parse(document.getElementById('map-figures').textContent);
// The base map, as main.lib.basemap describes it, or null for none.
const BASE = JSON.parse(document.getElementById('map-base').textContent);
// The team's usual area, [south, north, west, east].
const USUAL_AREA = JSON.parse(document.getElementById('map-usual-area').textContent);
const eventUrl = id => window.EVENT_URL.replace(/0\/$/, id + '/');
const LIST_FIRST = 100;      // rows listed before "Show all"

const css = getComputedStyle(document.querySelector('.event-map'));
const colour = name => css.getPropertyValue(name).trim();
// The types in their order, each drawn in the colour of the dot by its box under Filters (the page's style).
const TYPES = DATA.types.map(([key, , one]) =>
  ({ key, one, colour: getComputedStyle(document.querySelector(`.event-map-dot-${key}`)).backgroundColor }));
const TYPE = Object.fromEntries(TYPES.map(t => [t.key, t]));
const TYPE_KEYS = TYPES.map(t => t.key);
const COLOURS = TYPES.map(t => t.colour);   // a mark of several events counts its events by type, in this order
const EVENTS = EventMapLogic.prepareEvents(DATA.events, USUAL_AREA);
const MEMBERS = EventMapLogic.prepareMembers(DATA.members);
const AREAS = EVENTS.some(e => e.where === 'area');   // whether any event has only an area: see prepareEvents
// The Tag menu's choices, in its order: any tag (null), each tag, and No tag (''). A team with no tags has no menu.
const TAG_CHOICES = [null, ...DATA.tags, ''];
const tagMenu = document.getElementById('tag');

const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtDate = d => new Date(d + 'T12:00:00').toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });

// The filters as the page's address gives them, and whether the list is only the map's view.
const state = EventMapLogic.readAddress(location.search, TYPE_KEYS, EVENTS, DATA.tags);
function writeAddress() {
  const query = EventMapLogic.address(state, TYPE_KEYS).toString();
  history.replaceState(null, '', location.pathname + (query ? '?' + query : ''));
}

// ---- Marks: every mark one size, exact at coordinates and blurred over an area, as the events there were
// somewhere around it. One event is a dot in its type's colour, ringed in white; the events within 100 feet of
// each other are one dot with a dark edge, split in their types' colours by how many of each. How many shows
// beside it once the map is zoomed in close, and in its popup. A mark's counts are by colour, in the order of `fills`.
const MARK = 20;          // each mark's square, in CSS pixels, with room round the dot for an area's blur
const BLUR = 1;           // an area mark's blur, in CSS pixels
const COUNTS_FROM = 10;   // the zoom from which a mark's count shows beside it
const EDGE = colour('--chart-ink-secondary');   // round a mark of several events

function drawMark(ctx, counts, fills) {
  const total = counts.reduce((a, b) => a + b, 0), c = MARK / 2;
  ctx.beginPath(); ctx.arc(c, c, 6, 0, 2 * Math.PI); ctx.fillStyle = total > 1 ? EDGE : '#ffffff'; ctx.fill();
  let from = -Math.PI / 2;
  counts.forEach((n, k) => {
    if (!n) return;
    const to = from + 2 * Math.PI * n / total;
    ctx.beginPath(); ctx.moveTo(c, c); ctx.arc(c, c, 5, from, to); ctx.closePath(); ctx.fillStyle = fills[k]; ctx.fill();
    from = to;
  });
}
// A Gaussian blur of a canvas's pixels, `sigma` of them; done here, as Safari's canvas ignores ctx.filter.
// Colours are weighted by their opacity, so the clear pixels round a mark do not darken its edge.
function blur(canvas, sigma) {
  const ctx = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
  const image = ctx.getImageData(0, 0, w, h), px = image.data, reach = Math.ceil(3 * sigma);
  const weights = Array.from({ length: 2 * reach + 1 }, (_, i) => Math.exp(-((i - reach) ** 2) / (2 * sigma * sigma)));
  const total = weights.reduce((a, b) => a + b, 0);
  let values = Float32Array.from(px, (v, i) => i % 4 === 3 ? v : v * px[i - i % 4 + 3] / 255);
  for (const [dx, dy] of [[1, 0], [0, 1]]) {
    const out = new Float32Array(values.length);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) weights.forEach((weight, i) => {
      const sx = x + (i - reach) * dx, sy = y + (i - reach) * dy;
      if (sx < 0 || sy < 0 || sx >= w || sy >= h) return;
      for (let k = 0; k < 4; k++) out[(y * w + x) * 4 + k] += values[(sy * w + sx) * 4 + k] * weight / total;
    });
    values = out;
  }
  for (let i = 0; i < px.length; i += 4) {
    const alpha = values[i + 3];
    for (let k = 0; k < 3; k++) px[i + k] = alpha ? values[i + k] * 255 / alpha : 0;
    px[i + 3] = alpha;
  }
  ctx.putImageData(image, 0, 0);
}
function markCanvas(where, counts, fills = COLOURS) {
  const r = 2, canvas = document.createElement('canvas');
  canvas.width = canvas.height = MARK * r;
  const ctx = canvas.getContext('2d'); ctx.scale(r, r); drawMark(ctx, counts, fills);
  if (where === 'area') blur(canvas, BLUR * r);
  return canvas;
}
// A count beside a mark, in the page's own font, in grey ink with a white halo, so the map needs no font
// files of its own.
function countCanvas(text) {
  const r = 2, SIZE = 13, HALO = 1.5, canvas = document.createElement('canvas'), ctx = canvas.getContext('2d');
  const font = `500 ${SIZE}px ${getComputedStyle(document.body).fontFamily}`;
  ctx.font = font;
  canvas.width = Math.ceil((ctx.measureText(text).width + 2 * HALO) * r);
  canvas.height = Math.ceil((SIZE * 1.4 + 2 * HALO) * r);
  ctx.scale(r, r); ctx.font = font; ctx.textBaseline = 'middle'; ctx.lineJoin = 'round';
  ctx.lineWidth = 2 * HALO; ctx.strokeStyle = '#ffffff'; ctx.strokeText(text, HALO, canvas.height / r / 2);
  ctx.fillStyle = EDGE; ctx.fillText(text, HALO, canvas.height / r / 2);
  return canvas;
}
const swatch = (where, counts, fills) =>
  `<span class="event-map-swatch"><img src="${markCanvas(where, counts, fills).toDataURL()}" width="${MARK}" height="${MARK}" alt=""></span>`;
// The key: each kind of mark, in grey but for the mixed, in the types' own colours; the types' colours are on
// the dots by their boxes under Filters. With any event that has only an area, each kind's blurred mark is
// beside its mark at coordinates, under the two names.
function keyHtml() {
  const grey = [colour('--chart-muted')];
  const rows = [['One event', [1], grey], ['Several', [2], grey], ['Mixed types', COLOURS.map(() => 1), COLOURS]];
  const wheres = AREAS ? ['coordinates', 'area'] : ['coordinates'];
  const heads = AREAS ? '<span></span>' + wheres.map(where => `<span class="event-map-key-head">${WHERE_NAMES[where]}</span>`).join('') : '';
  return heads + rows.map(([name, counts, fills]) =>
    `<span>${name}</span>` + wheres.map(where => swatch(where, counts, fills)).join('')).join('');
}

// A place's events with coordinates are one mark and its events with only an area another, never one; where
// a place has both, the area's is set a few pixels off, so both show.
const OFFSET = ['interpolate', ['linear'], ['zoom'],
  ...[[5, 3], [9, 5], [13, 8]].flatMap(([zoom, px]) => [zoom, ['match', ['get', 'slot'], 1, ['literal', [-px, px]], ['literal', [0, 0]]]])];

// Each mark drawn by its id: its place, {at, where}, and its events, newest first.
let marked = new Map();
function marks(list) {
  const made = EventMapLogic.marks(list, TYPE_KEYS);
  marked = made.marked;
  return made.data;
}

// ---- The map: the base map (js/event-map-base.js), with the marks over it.
function mapStyle(list, base) {
  const sources = Object.assign({}, base.sources, { marks: { type: 'geojson', data: marks(list) } });
  const layers = base.layers.slice();
  // The marks over an area, then those at coordinates, so an exact mark is never under a blurred one.
  for (const where of ['area', 'coordinates'])
    layers.push({ id: `marks-${where}`, type: 'symbol', source: 'marks', filter: ['==', ['get', 'where'], where],
      layout: { 'icon-image': ['get', 'mark'], 'icon-offset': OFFSET, 'icon-allow-overlap': true,
                'icon-ignore-placement': true, 'symbol-sort-key': ['get', 'order'] } });
  // How many events a mark is, beside it, once zoomed in close (countCanvas); a count that would cover another
  // is left out.
  layers.push({ id: 'counts', type: 'symbol', source: 'marks', minzoom: COUNTS_FROM, filter: ['>', ['get', 'count'], 1],
    layout: { 'icon-image': ['concat', 'ct-', ['to-string', ['get', 'count']]], 'icon-anchor': 'left',
              'icon-offset': [5, 0], 'symbol-sort-key': ['-', ['get', 'order']] } });
  return { version: 8, sources, layers };
}

let map;   // the map, once its base map (js/event-map-base.js) is loaded
let popup; // the popup that is open, if any

// The map opens on the marks in the team's usual area, or with none there, on all of them; with none at all,
// on the usual area itself.
function fitTo(list, animate) {
  const drawn = list.filter(e => e.at), home = drawn.filter(e => e.home);
  const bounds = new maplibregl.LngLatBounds();
  for (const e of home.length ? home : drawn) bounds.extend([e.at[1], e.at[0]]);
  if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 40, maxZoom: 11, animate });
  else map.fitBounds([[USUAL_AREA[2], USUAL_AREA[0]], [USUAL_AREA[3], USUAL_AREA[1]]], { animate });
}

// A popup lists the events of each mark clicked, under a header that stays at the top as they scroll: the
// place, how many, and a button that filters the map and the list to them.
function popupHtml(ids) {
  return '<div class="event-map-pop">' + ids.map(id => {
    const { at, where, events } = marked.get(id), first = events[0];
    const place = esc(placeLabel({ where, at, name: first.name })) +
      (where === 'area' ? ` <span class="text-muted">${esc(first.source)}</span>` : '');
    const here = state.place && state.place.where === where && state.place.at === at;
    return `<section><div class="event-map-pop-head"><strong>${place}</strong>` +
      `<span class="text-muted">${fmt(events.length)} event${events.length === 1 ? '' : 's'}</span>` +
      (here ? '' : `<button type="button" class="btn btn-outline-secondary btn-sm" data-mark="${id}">Filter here</button>`) + '</div><ul>' +
      events.map(e => `<li><span class="event-map-dot event-map-dot-${e.type}" aria-hidden="true"></span><a href="${eventUrl(e.id)}">${esc(e.title)}</a>` +
        `<div class="text-muted">${fmtDate(e.date)} · ${esc(TYPE[e.type].one)}${e.leaders ? ' · Led by ' + esc(e.leaders) : ''}` +
        `${e.location ? ' · ' + esc(e.location) : ''}</div></li>`).join('') + '</ul></section>';
  }).join('') + '</div>';
}

// ---- The list under the map.
let listAll = false;
// The list's On the map: the event's coordinates, its area, Virtual, or a dash where nothing can be drawn.
function whereText(e) {
  if (e.at) return `<span class="text-nowrap">${esc(placeLabel(e))}</span>`;
  return e.where === 'online' ? WHERE_NAMES.online : `<span class="text-muted" title="${WHERE_NAMES.none}">–</span>`;
}

// The events listed: all those picked, or only those whose marks are in the map's view.
function viewed(picks) {
  if (!state.inView || !map) return picks;
  const bounds = map.getBounds();
  return picks.filter(e => e.at && bounds.contains([e.at[1], e.at[0]]));
}

function renderList(picks) {
  const list = viewed(picks);
  document.getElementById('list-note').textContent = EventMapLogic.noteText(list, state.inView ? picks.length : undefined) +
    (list.some(e => e.where === 'none' || e.where === 'area')
      ? " Add a missing Lat/Lon on the event's page." : '');
  const rows = listAll ? list : list.slice(0, LIST_FIRST);
  document.getElementById('list').innerHTML = rows.map(e =>
    `<tr class="member"><td class="event-list-date">${fmtDate(e.date)}</td><td>${esc(TYPE[e.type].one)}` +
    `${e.tags.length ? ` <span class="text-muted">· ${esc(e.tags.join(', '))}</span>` : ''}</td>` +
    `<td><a href="${eventUrl(e.id)}">${esc(e.title)}</a></td><td>${esc(e.leaders)}</td><td class="event-list-location">${esc(e.location)}</td>` +
    `<td>${whereText(e)}</td></tr>`).join('');
  const more = document.getElementById('more');
  more.innerHTML = rows.length < list.length ? `<button type="button" class="btn btn-outline-secondary btn-sm">Show all ${fmt(list.length)}</button>` : '';
  if (more.firstChild) more.firstChild.addEventListener('click', () => { listAll = true; renderList(picks); });
}

// ---- Drawing it all.
let picks = [];
// Every change of what is picked redraws the marks and fits the map to them.
function render() {
  const list = picks = EventMapLogic.shown(state, EVENTS, MEMBERS);
  document.getElementById('matches').textContent = EventMapLogic.matchesText(state, MEMBERS);
  document.getElementById('reset-filters').disabled = !EventMapLogic.filtered(state, TYPE_KEYS);
  // A menu, date or text box set to anything but its start stands out; boxes ticked show it themselves.
  const set = { ...(tagMenu && { tag: state.tag !== null }), years: state.year, from: state.year === 'between' && state.from, to: state.year === 'between' && state.to,
                search: state.search.trim(), leaders: state.leaders.trim(), names: state.names.trim() };
  for (const [id, value] of Object.entries(set)) document.getElementById(id).classList.toggle('event-map-set', Boolean(value));
  // A place shows among the filters only once one is picked, from a mark's popup.
  document.getElementById('place-row').hidden = !state.place;
  if (state.place) document.getElementById('place-text').textContent = placeLabel(state.place);
  renderList(list);
  if (popup) popup.remove();   // its marks are about to be drawn anew
  if (map && map.getSource('marks')) {
    map.getSource('marks').setData(marks(list));
    fitTo(list, true);
  }
  writeAddress();
}

// The controls, each showing the filter it sets as it is.
const TEXTS = ['names', 'search', 'leaders'];                       // the text boxes, each its filter's name
const BOXES = { types: 'types', time: 'time', wheres: 'where', among: 'among' };    // each group of boxes' name, by its filter
function showFilters() {
  for (const [key, name] of Object.entries(BOXES)) {
    for (const input of document.querySelectorAll(`input[name=${name}]`)) input.checked = state[key].has(input.value);
  }
  if (tagMenu) tagMenu.selectedIndex = TAG_CHOICES.indexOf(state.tag);
  document.getElementById('years').value = state.year;
  document.getElementById('between').hidden = state.year !== 'between';
  document.getElementById('from').value = state.from;
  document.getElementById('to').value = state.to;
  for (const key of TEXTS) document.getElementById(key).value = state[key];
}

let typing;   // the text boxes' changes, made once typing pauses
function controls() {
  const years = document.getElementById('years');
  const all = [...new Set(EVENTS.map(e => e.year))].sort().reverse();
  years.innerHTML = '<option value="">All years</option>' + all.map(y => `<option value="${y}">${y}</option>`).join('') +
    '<option value="between">Between dates</option>';
  showFilters();
  const changed = () => { listAll = false; render(); };   // a filter was set: the list starts short again
  for (const [key, name] of Object.entries(BOXES)) {
    for (const input of document.querySelectorAll(`input[name=${name}]`)) {
      input.addEventListener('change', () => {
        input.checked ? state[key].add(input.value) : state[key].delete(input.value);
        changed();
      });
    }
  }
  for (const input of document.querySelectorAll('input[name=list]')) {
    input.checked = (input.value === 'view') === state.inView;
    input.addEventListener('change', () => { state.inView = input.value === 'view'; listAll = false; renderList(picks); writeAddress(); });
  }
  if (tagMenu) tagMenu.addEventListener('change', () => { state.tag = TAG_CHOICES[tagMenu.selectedIndex]; changed(); });
  const from = document.getElementById('from'), to = document.getElementById('to');
  years.addEventListener('change', () => {
    state.year = years.value; document.getElementById('between').hidden = state.year !== 'between'; changed();
  });
  from.addEventListener('change', () => { state.from = from.value; changed(); });
  to.addEventListener('change', () => { state.to = to.value; changed(); });
  for (const key of TEXTS) {
    const box = document.getElementById(key);
    box.addEventListener('input', () => {
      clearTimeout(typing);
      typing = setTimeout(() => { for (const k of TEXTS) state[k] = document.getElementById(k).value; changed(); }, 250);
    });
  }
  document.getElementById('place-clear').addEventListener('click', () => { state.place = null; changed(); });
  // Every filter back as it starts; the list keeps its choice.
  document.getElementById('reset-filters').addEventListener('click', () => {
    clearTimeout(typing);
    Object.assign(state, EventMapLogic.unfiltered(TYPE_KEYS));
    showFilters(); changed();
  });
}

// Filters the map and the list to a mark's place, from its popup.
function filterTo(id) {
  const { at, where, events } = marked.get(id);
  state.place = { where, at, name: events[0].name || '' };
  listAll = false;
  render();
}

async function start() {
  controls();
  const key = document.getElementById('map-key');
  key.innerHTML = keyHtml();
  key.classList.toggle('event-map-key-areas', AREAS);
  document.getElementById('where-area').parentElement.hidden = !AREAS;
  render();
  // The list is up; the map follows once its base map is loaded. Its credit always shows in full, as map
  // services ask.
  map = new maplibregl.Map({ container: 'map', style: mapStyle(picks, await EventMapBase.load(BASE)), center: [0, 0], zoom: 1, maxZoom: 17,
                             attributionControl: { compact: false } });
  // Heard from the first fit on, so a list of only the map's view starts as that view.
  map.on('moveend', () => { if (state.inView) renderList(picks); });
  fitTo(picks, false);
  // Each mark and count is drawn the first time the map asks for it.
  map.on('styleimagemissing', e => {
    const mark = /^mk-(coordinates|area)-([\d.]+)$/.exec(e.id), count = /^ct-(\d+)$/.exec(e.id);
    const canvas = mark ? markCanvas(mark[1], mark[2].split('.').map(Number)) : count ? countCanvas(count[1]) : null;
    if (canvas && !map.hasImage(e.id))
      map.addImage(e.id, canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height), { pixelRatio: 2 });
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  // Under them, a button that frames the marks picked again, as a change of filters does, drawn as the
  // map's own buttons are: a mark in a frame, not the frame alone, which is the usual sign for a full screen.
  const fit = document.createElement('div');
  fit.className = 'maplibregl-ctrl maplibregl-ctrl-group';
  fit.innerHTML = '<button type="button" class="event-map-fit" title="Zoom to fit" aria-label="Zoom to fit">' +
    '<svg width="15" height="15" viewBox="0 0 15 15" fill="none" stroke="#333" stroke-width="2" aria-hidden="true">' +
    '<path d="M1 5V1h4M10 1h4v4M14 10v4h-4M5 14H1v-4"/><circle cx="7.5" cy="7.5" r="2" fill="#333" stroke="none"/></svg></button>';
  fit.firstChild.addEventListener('click', () => fitTo(picks, true));
  map.addControl({ onAdd: () => fit, onRemove: () => fit.remove() }, 'top-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'imperial' }), 'bottom-left');
  const MARK_LAYERS = ['marks-coordinates', 'marks-area'];
  map.on('mouseenter', MARK_LAYERS, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', MARK_LAYERS, () => { map.getCanvas().style.cursor = ''; });
  map.on('click', e => {
    const p = e.point;
    const hits = map.queryRenderedFeatures([[p.x - 6, p.y - 6], [p.x + 6, p.y + 6]], { layers: MARK_LAYERS });
    const ids = [...new Set(hits.map(h => h.properties.id))].filter(id => marked.has(id));
    if (!ids.length) return;
    // A popup is up to 360 pixels wide, and on a phone no wider than the map. It sits beside its mark where
    // there is room, and on a narrow map above or below it, on the side with more room, the map moving under
    // it until it shows whole.
    const at = marked.get(ids[0]).at, frame = map.getContainer().getBoundingClientRect();
    const wide = Math.min(360, frame.width - 40), spot = map.project([at[1], at[0]]);
    const anchor = frame.width < 2 * wide ? (spot.y > frame.height / 2 ? 'bottom' : 'top') : undefined;
    popup = new maplibregl.Popup({ maxWidth: `${wide}px`, anchor, className: 'event-map-popup' })
      .setLngLat([at[1], at[0]]).setHTML(popupHtml(ids)).addTo(map);
    if (anchor) {
      const box = popup.getElement().getBoundingClientRect(), MARGIN = 10;
      const over = (start, end, from, to) => Math.max(0, end - to + MARGIN) - Math.max(0, from - start + MARGIN);
      const dx = over(box.left, box.right, frame.left, frame.right), dy = over(box.top, box.bottom, frame.top, frame.bottom);
      if (dx || dy) map.panBy([dx, dy]);
    }
    popup.getElement().addEventListener('click', click => {
      const button = click.target.closest('button[data-mark]');
      if (button) filterTo(button.dataset.mark);
    });
  });
}

start();
// Coming back to the page, a browser may put its own remembered values in the boxes, or blank them: show the
// filters as they are again.
window.addEventListener('pageshow', () => setTimeout(showFilters, 0));
})();
