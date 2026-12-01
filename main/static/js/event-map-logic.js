// The event map's rules (reports/event-map.html), with no page in them: which events the filters pick, whom a
// typed name names, how events gather into marks, and how the filters are kept in the page's address.
// js/event-map.js draws what these decide. They are tested on their own, with Node:
//   node --test main/tests/js/
(function (logic) {
'use strict';

const KINDS = ['member', 'alum', 'guest'];   // whom Include picks among
const TIMES = ['logged', 'ahc', 'none'];     // the time logged on an event: some, only as AHC, none
// How the map knows where an event was, each by its name in the On the map filter, in the filter's order.
const WHERE_NAMES = { coordinates: 'Coordinates', area: 'Area only', none: 'No location', online: 'Virtual' };
const WHERES = Object.keys(WHERE_NAMES);
const SAME_PLACE = 30.48;    // metres: events within 100 feet of each other are at one place

const fmt = n => n.toLocaleString('en-US');
const eitherOf = items => items.length < 2 ? items.join('') : items.slice(0, -1).join(', ') + ' or ' + items[items.length - 1];
const wordsOf = text => text.toLowerCase().split(/\s+/).filter(Boolean);
// A name's words, in a leaders text or typed for one: "Mary-Jo, Ann" is mary, jo and ann.
const nameWords = text => text.toLowerCase().split(/[^\p{L}\p{N}']+/u).filter(Boolean);
function metres(a, b) {
  const k = Math.PI / 180, x = (b[1] - a[1]) * k * Math.cos((a[0] + b[0]) / 2 * k), y = (b[0] - a[0]) * k;
  return Math.hypot(x, y) * 6371000;
}

// ---- Places.
// Events within 100 feet of a place's first spot share it, the busiest spots placed first, so a place sits
// where most of its events are. Each event with somewhere to draw it is given its place, {at}, once, among
// all the events: so a place is the same events whatever the filters pick, on its mark, in its popup and
// when the map is filtered to it. Spots are found through a grid of cells larger than 100 feet.
const CELL = 0.001;          // degrees: over 70 metres east to west anywhere in the lower 48
function place(all) {
  const spots = new Map();
  for (const e of all.filter(e => e.at)) {
    const k = e.at.join();
    if (!spots.has(k)) spots.set(k, []);
    spots.get(k).push(e);
  }
  const grid = new Map();
  for (const events of [...spots.values()].sort((a, b) => b.length - a.length)) {
    const at = events[0].at, i = Math.floor(at[0] / CELL), j = Math.floor(at[1] / CELL);
    let found;
    for (let di = -1; di <= 1 && !found; di++) {
      for (let dj = -1; dj <= 1 && !found; dj++) {
        found = (grid.get(`${i + di},${j + dj}`) || []).find(p => metres(p.at, at) <= SAME_PLACE);
      }
    }
    if (!found) {
      found = { at };
      grid.set(`${i},${j}`, (grid.get(`${i},${j}`) || []).concat([found]));
    }
    for (const e of events) e.place = found;
  }
  return all;
}

// ---- The events and people, as main.lib.event_map gives them, made ready to filter.
// An event is drawn at its coordinates, wherever they are, though the map opens on those inside the team's
// usual area, [south, north, west, east] (home).
//
// An event with no coordinates may instead have an area: `area`, [lat, lon], with its `name` and the `source`
// that placed it, for an event known only to have been around a town, county or park. Nothing gives events
// areas yet, so none is drawn; the page is ready for them, so that whatever does later (a list of places, a
// lookup) needs no new design. An area's mark is the mark at coordinates, blurred, under the exact marks;
// and with any event that has one, "Area only" shows in the On the map filter, the key, the note and the list.
function prepareEvents(events, usualArea) {
  const [south, north, west, east] = usualArea;
  const inUsualArea = ([lat, lon]) => south <= lat && lat <= north && west <= lon && lon <= east;
  return place(events.map(e => Object.assign({}, e, {
    year: e.date.slice(0, 4), titled: e.title.toLowerCase(),
    led: nameWords(e.leaders),
    memberSet: new Set(e.members), ahcSet: new Set(e.ahc), listedSet: new Set(e.listed),
    at: e.coordinates || e.area || null,
    where: e.coordinates ? 'coordinates' : e.area ? 'area' : e.online ? 'online' : 'none',
    home: e.coordinates ? inUsualArea(e.coordinates) : Boolean(e.area), place: null,
  })));
}
// Everyone listed on an event, [id, name, kind], each a member on the roster now, an alum or a guest: a typed
// word names those a first or last name of whom starts with it.
const prepareMembers = members =>
  members.map(([id, name, kind]) => ({ id, name, kind, parts: name.toLowerCase().split(/[\s-]+/) }));

// ---- The filters, as they are before any is set, and as the page's address keeps them.
// The tag picked is null for any, a tag's name, or '' for events with no tag.
const unfiltered = typeKeys => ({ types: new Set(typeKeys), tag: null, time: new Set(['logged']), year: '', from: '', to: '',
  names: '', among: new Set(['member', 'alum']), search: '', leaders: '', wheres: new Set(WHERES), place: null });
const same = (a, b) => a.size === b.size && [...a].every(x => b.has(x));

// A place picked from a mark's popup, {where, at, name}: the events of that kind at the place whose spot is `at`.
function placeFrom(text, events) {
  const m = /^(coordinates|area):(-?[\d.]+),(-?[\d.]+)$/.exec(text || '');
  const at = m && [+m[2], +m[3]];
  if (!m || !at.every(Number.isFinite)) return null;
  const one = events.find(e => e.where === m[1] && metres(e.place.at, at) <= SAME_PLACE);
  return one ? { where: m[1], at: one.place.at, name: one.name || '' } : null;
}
// What a place is called, wherever it is named: its coordinates, or its area's name.
const placeLabel = place => place.where === 'coordinates'
  ? `${place.at[0].toFixed(5)}, ${place.at[1].toFixed(5)}` : `Area: ${place.name}`;

// The filters, and whether the list is only the map's view (inView), as an address's query gives them. `tags`
// are the names of the tags an event may carry.
function readAddress(search, typeKeys, events, tags = []) {
  const q = new URLSearchParams(search), state = Object.assign(unfiltered(typeKeys), { inView: q.get('list') === 'view' });
  const picked = (key, allowed) => new Set(q.get(key).split(',').filter(value => allowed.includes(value)));
  if (q.has('types')) state.types = picked('types', typeKeys);
  if (q.get('tag') === '' || tags.includes(q.get('tag'))) state.tag = q.get('tag');
  if (q.has('time')) state.time = picked('time', TIMES);
  if (q.has('among')) state.among = picked('among', KINDS);
  if (q.has('where')) state.wheres = picked('where', WHERES);
  const years = q.get('years');   // a year with events, or 'between'
  state.year = years === 'between' || events.some(e => e.year === years) ? years : '';
  for (const key of ['names', 'search', 'leaders']) state[key] = q.get(key) || '';
  for (const key of ['from', 'to']) state[key] = /^\d{4}-\d{2}-\d{2}$/.test(q.get(key)) ? q.get(key) : '';   // a date as its box gives it
  state.place = placeFrom(q.get('place'), events);
  return state;
}
// The address's query for the filters and the list's choice: each only where it is not as it starts.
function address(state, typeKeys) {
  const q = new URLSearchParams(), start = unfiltered(typeKeys);
  if (!same(state.types, start.types)) q.set('types', typeKeys.filter(k => state.types.has(k)).join(','));
  if (state.tag !== null) q.set('tag', state.tag);
  if (!same(state.time, start.time)) q.set('time', TIMES.filter(t => state.time.has(t)).join(','));
  if (state.year) q.set('years', state.year);
  if (state.year === 'between') { if (state.from) q.set('from', state.from); if (state.to) q.set('to', state.to); }
  if (state.names.trim()) q.set('names', state.names.trim());
  if (!same(state.among, start.among)) q.set('among', KINDS.filter(k => state.among.has(k)).join(','));
  if (state.search.trim()) q.set('search', state.search.trim());
  if (state.leaders.trim()) q.set('leaders', state.leaders.trim());
  if (!same(state.wheres, start.wheres)) q.set('where', WHERES.filter(w => state.wheres.has(w)).join(','));
  if (state.place) q.set('place', `${state.place.where}:${state.place.at.join(',')}`);
  if (state.inView) q.set('list', 'view');
  return q;
}
// Whether any filter is set; the list's choice is not one.
const filtered = (state, typeKeys) => [...address(state, typeKeys).keys()].some(key => key !== 'list');

// ---- Which events the filters pick.
// The people each typed name picks, among the kinds picked under Include: [{word, members}]. Words that
// together start one person's names in order, such as "ann zed", name that person; any other word names
// everyone with a first or last name starting with it. The longest run of words that names someone is taken
// first, from the left; a comma keeps words apart.
function named(state, members) {
  const pickable = members.filter(m => state.among.has(m.kind));
  const fits = (words, m) => m.parts.some((_, p) => words.every((w, k) => (m.parts[p + k] || '').startsWith(w)));
  const names = [];
  for (const part of state.names.toLowerCase().split(',')) {
    const words = part.split(/[\s-]+/).filter(Boolean);
    for (let i = 0; i < words.length;) {
      let j = words.length;
      while (j > i + 1 && !pickable.some(m => fits(words.slice(i, j), m))) j--;
      const run = words.slice(i, j);
      names.push({ word: run.join(' '), members: pickable.filter(m => fits(run, m)) });
      i = j;
    }
  }
  return names;
}
// Under the names box: whom each word names.
function matchesText(state, members) {
  return named(state, members).map(p => `${p.word}: ${p.members.length > 3 ? `${p.members.length} people`
    : p.members.length ? eitherOf(p.members.map(m => m.name))
    : 'no one'}`).join(' · ');
}

// The event's one time among the kinds of people picked under Include: the most any of them on it logged,
// 'logged', else 'ahc', else 'none'; or null when none of them is on it. An event with no one on it is 'none'
// whatever is picked.
function timeAmong(state, e) {
  const on = KINDS.filter(k => e.times[k]), kinds = on.filter(k => state.among.has(k));
  return TIMES.find(t => kinds.some(k => e.times[k] === t)) || (on.length ? null : 'none');
}
// A member's time on the event: 'logged', 'ahc', 'none', or null when they weren't listed on it.
const timeOf = (e, id) => e.memberSet.has(id) ? 'logged' : e.ahcSet.has(id) ? 'ahc' : e.listedSet.has(id) ? 'none' : null;

function dateOk(state, e) {
  if (state.year === 'between') return (!state.from || e.date >= state.from) && (!state.to || e.date <= state.to);
  return !state.year || e.year === state.year;
}

// The events the filters pick. The event carries the tag picked, or with No tag picked, carries none. The title holds every word typed for it, and the leaders text a word starting
// with every one typed for it. With names typed, each name must be on the event, and the most time anyone
// it names logged there picked under Logged time; without, the event's one time among the kinds picked under
// Include (timeAmong) must be picked: so it has one of them on it, or no one at all.
function shown(state, events, members) {
  const words = wordsOf(state.search), leaders = nameWords(state.leaders), people = named(state, members), place = state.place;
  return events.filter(e => state.types.has(e.type) && dateOk(state, e) && state.wheres.has(e.where) &&
    (state.tag === null || (state.tag ? e.tags.includes(state.tag) : !e.tags.length)) &&
    words.every(w => e.titled.includes(w)) &&
    leaders.every(w => e.led.some(l => l.startsWith(w))) &&
    (people.length ? people.every(({ members }) => state.time.has(TIMES.find(t => members.some(m => timeOf(e, m.id) === t))))
                   : state.time.has(timeAmong(state, e))) &&
    (!place || (e.where === place.where && e.place.at === place.at)));
}

// How many events are listed, and how many of them are placed each way; `of`, when the list is only those in
// the map's view, is how many are picked.
function noteText(list, of) {
  const count = where => list.filter(e => e.where === where).length;
  const parts = WHERES.filter(count).map(where => `${fmt(count(where))} ${WHERE_NAMES[where].toLowerCase()}`);
  const events = of === undefined ? `${fmt(list.length)} event${list.length === 1 ? '' : 's'}`
    : `${fmt(list.length)} of ${fmt(of)} events in view`;
  return `${events}${parts.length ? ': ' + parts.join(', ') : ''}.`;
}

// ---- Marks.
// The marks for these events: `marked`, each mark by its id, {at, where, events}, its events newest first;
// and `data`, the marks as GeoJSON for the map, one for each place these events have (place). A place's events with coordinates are one mark and its events
// with only an area another, never one (slot 0 and 1: the area's is drawn a few pixels off, so both show).
// `typeKeys` are the event types in their order: a mark counts its events by type, and is named for its place
// and those counts, as "mk-coordinates-2.0.1.0".
function marks(list, typeKeys) {
  const marked = new Map(), features = [];
  const rank = Object.fromEntries(typeKeys.map((key, i) => [key, i]));
  const placed = new Map();
  for (const e of list.filter(e => e.place)) placed.set(e.place, (placed.get(e.place) || []).concat([e]));
  [...placed].forEach(([place, here], p) => {
    ['coordinates', 'area'].map(where => here.filter(e => e.where === where)).filter(events => events.length)
      .forEach((events, slot) => {
        const id = `${p}-${slot}`, where = events[0].where, counts = typeKeys.map(() => 0);
        for (const e of events) counts[rank[e.type]]++;
        marked.set(id, { at: place.at, where, events: events.sort((a, b) => b.date.localeCompare(a.date)) });
        // Of marks of one kind, one with an operation is drawn over one with a training at most, and so on in
        // the types' order; and of those, one of more events over one of fewer, here or at a place nearby.
        const top = Math.min(...events.map(e => rank[e.type]));
        features.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [place.at[1], place.at[0]] },
          properties: { id, slot, count: events.length, where, mark: `mk-${where}-${counts.join('.')}`,
                        order: (typeKeys.length - top) * 10000 + events.length } });
      });
  });
  return { marked, data: { type: 'FeatureCollection', features } };
}

Object.assign(logic, { KINDS, TIMES, WHERE_NAMES, WHERES, fmt, prepareEvents, prepareMembers,
  unfiltered, placeLabel, readAddress, address, filtered, named, matchesText, shown, noteText, marks });
})(typeof module === 'object' ? module.exports : (window.EventMapLogic = {}));
