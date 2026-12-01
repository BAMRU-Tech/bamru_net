// Tests of the event map's rules (main/static/js/event-map-logic.js). Run with Node 18 or later:
//   node --test main/tests/js/
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const logic = require('../../static/js/event-map-logic.js');

const KEYS = ['operation', 'training', 'community', 'meeting'];
const USUAL_AREA = [32, 42, -125, -114];
const HERE = [37.5, -122.2], NEARBY = [37.50005, -122.2], ELSEWHERE = [38.5, -121.5], FAR_AWAY = [45.0, -100.0];
const MEMBERS = logic.prepareMembers([[1, 'Ann Zed', 'member'], [2, 'Ann Other', 'alum'], [3, 'Bob Guest', 'guest'],
                                      [4, 'Mary-Jo Annable', 'member']]);

let nextId = 1;
function event(given = {}) {
  return Object.assign({ id: nextId++, type: 'training', tags: [], title: 'Rock Skills', date: '2024-03-02', times: { member: 'logged' },
                         leaders: '', location: '', members: [], ahc: [], listed: [] }, given);
}
const prepare = events => logic.prepareEvents(events, USUAL_AREA);
const filters = set => Object.assign(logic.unfiltered(KEYS), { inView: false }, set);
const ids = list => list.map(e => e.id);

test('an event is at its coordinates, else its area, else virtual or nowhere', () => {
  const [exact, away, area, virtual, none] = prepare([event({ coordinates: HERE }), event({ coordinates: FAR_AWAY }),
    event({ area: HERE, name: 'Sometown' }), event({ online: true }), event()]);
  assert.deepEqual([exact, away, area, virtual, none].map(e => e.where), ['coordinates', 'coordinates', 'area', 'online', 'none']);
  assert.deepEqual([exact, away, area, none].map(e => e.home), [true, false, true, false]);
  assert.equal(none.at, null);
});

test('a typed word names everyone whose first or last name starts with it, among the kinds included', () => {
  const names = set => logic.named(filters(set), MEMBERS).map(n => [n.word, n.members.map(m => m.id)]);
  assert.deepEqual(names({ names: 'ann' }), [['ann', [1, 2, 4]]]);
  assert.deepEqual(names({ names: 'ann', among: new Set(['member']) }), [['ann', [1, 4]]]);
  assert.deepEqual(names({ names: 'bob' }), [['bob', []]]);
  assert.deepEqual(names({ names: 'bob', among: new Set(['guest']) }), [['bob', [3]]]);
  assert.deepEqual(names({ names: 'jo' }), [['jo', [4]]]);     // either half of a hyphenated name
});

test('words that start one person\'s names in order name just that person; a comma keeps words apart', () => {
  const names = text => logic.named(filters({ names: text }), MEMBERS).map(n => [n.word, n.members.map(m => m.id)]);
  assert.deepEqual(names('ann zed'), [['ann zed', [1]]]);
  assert.deepEqual(names('ann, zed'), [['ann', [1, 2, 4]], ['zed', [1]]]);
  assert.deepEqual(names('ann bob'), [['ann', [1, 2, 4]], ['bob', []]]);
  assert.equal(logic.matchesText(filters({ names: 'ann zed, nobody' }), MEMBERS), 'ann zed: Ann Zed · nobody: no one');
});

test('the filters pick by type, date, title and where the event is', () => {
  const [op, training, old, virtual] = prepare([event({ type: 'operation', title: 'Search for a hiker' }),
    event({ coordinates: HERE }), event({ date: '2019-06-01' }), event({ online: true })]);
  const all = [op, training, old, virtual], picked = set => ids(logic.shown(filters(set), all, MEMBERS));
  assert.deepEqual(picked({}), ids(all));
  assert.deepEqual(picked({ types: new Set(['operation']) }), [op.id]);
  assert.deepEqual(picked({ year: '2019' }), [old.id]);
  assert.deepEqual(picked({ year: 'between', from: '2020-01-01' }), ids([op, training, virtual]));
  assert.deepEqual(picked({ search: 'rock  SKILLS' }), ids([training, old, virtual]));
  assert.deepEqual(picked({ wheres: new Set(['coordinates']) }), [training.id]);
  assert.deepEqual(picked({ wheres: new Set(['online']) }), [virtual.id]);
});

test('a tag picks the events that carry it, and No tag those that carry none', () => {
  const [rock, both, bare] = prepare([event({ tags: ['Rock'] }), event({ tags: ['Rock', 'Snow'] }), event()]);
  const picked = tag => ids(logic.shown(filters({ tag }), [rock, both, bare], MEMBERS));
  assert.deepEqual([picked(null), picked('Rock'), picked('Snow'), picked('')],
                   [ids([rock, both, bare]), ids([rock, both]), [both.id], [bare.id]]);
});

test('Logged time is one for each event, among the kinds included who are on it; or with names typed, each named person\'s', () => {
  const [unit, called, ahcOnly, mixed, empty] = prepare([event({ times: { member: 'logged', alum: 'none' }, members: [1], listed: [2] }),
    event({ times: { member: 'none', guest: 'logged' }, listed: [1] }),
    event({ type: 'operation', times: { member: 'ahc' }, ahc: [1] }),
    event({ times: { member: 'ahc', alum: 'none', guest: 'logged' } }), event({ times: {} })]);
  const all = [unit, called, ahcOnly, mixed, empty], picked = set => ids(logic.shown(filters(set), all, MEMBERS));
  assert.deepEqual(picked({}), [unit.id]);
  assert.deepEqual(picked({ time: new Set(['none', 'ahc']) }), ids([called, ahcOnly, mixed, empty]));
  // Include picks the events with those kinds on, and whose time counts.
  assert.deepEqual(picked({ among: new Set(['guest']) }), ids([called, mixed]));
  // ...and an event with no one on it is always under None.
  assert.deepEqual(picked({ among: new Set(['alum']), time: new Set(['none']) }), ids([unit, mixed, empty]));
  assert.deepEqual(picked({ among: new Set(['alum']), time: new Set(['logged', 'ahc']) }), []);
  // Each event is under one time only, so the three together pick each once.
  for (const among of [['member'], ['member', 'alum'], ['member', 'alum', 'guest'], []]) {
    const each = logic.TIMES.map(t => picked({ among: new Set(among), time: new Set([t]) }));
    assert.deepEqual(each.flat().sort(), picked({ among: new Set(among), time: new Set(logic.TIMES) }).sort());
  }
  // With no kind included, only the events with no one on them are left.
  assert.deepEqual(picked({ among: new Set(), time: new Set(logic.TIMES) }), [empty.id]);
  assert.deepEqual(picked({ names: 'ann zed' }), [unit.id]);
  assert.deepEqual(picked({ names: 'ann zed', time: new Set(['logged', 'ahc', 'none']) }), ids([unit, called, ahcOnly]));
  assert.deepEqual(picked({ names: 'ann other', time: new Set(['none']) }), [unit.id]);    // listed, no time
  // "ann" names both on the first event: it is under the most either logged, and not under None too.
  assert.deepEqual(picked({ names: 'ann', time: new Set(['none']) }), [called.id]);
  assert.deepEqual(picked({ names: 'ann' }), [unit.id]);
});

test('leaders match words of the leaders text, whoever is included', () => {
  const led = prepare([event({ leaders: 'Ann Zed, County OES' })]);
  const picked = set => logic.shown(filters(set), led, MEMBERS).length;
  assert.equal(picked({ leaders: 'ann' }), 1);
  assert.equal(picked({ leaders: 'county' }), 1);
  assert.equal(picked({ leaders: 'bob' }), 0);
  assert.equal(picked({ leaders: 'Ann Zed, County' }), 1);     // typed as the list writes them, commas and all
});

test('a place picks the events of its kind on its mark', () => {
  const [here, nearby, elsewhere, area] = prepare([event({ coordinates: HERE }), event({ coordinates: NEARBY }),
    event({ coordinates: ELSEWHERE }), event({ area: HERE, name: 'Sometown' })]);
  const all = [here, nearby, elsewhere, area];
  const picked = where => ids(logic.shown(filters({ place: { where, at: here.place.at, name: '' } }), all, MEMBERS));
  assert.deepEqual(picked('coordinates'), [here.id, nearby.id]);
  assert.deepEqual(picked('area'), [area.id]);
});

test('a place holds the same events on its mark and when filtered to, with another place within 100 feet', () => {
  // Three spots in a row, 25 metres apart: the middle one joins the busiest, and stays out of the other's place.
  const MIDDLE = [37.500225, -122.2], END = [37.50045, -122.2];
  const all = prepare([event({ coordinates: HERE }), event({ coordinates: HERE }), event({ coordinates: HERE }),
    event({ coordinates: MIDDLE }), event({ coordinates: END }), event({ coordinates: END })]);
  const sizes = [...logic.marks(all, KEYS).marked.values()].map(mark =>
    [mark.events.length, logic.shown(filters({ place: { where: 'coordinates', at: mark.at, name: '' } }), all, MEMBERS).length]);
  assert.deepEqual(sizes, [[4, 4], [2, 2]]);
});

test('events within 100 feet are one mark, counted by type; an area\'s events are a mark of their own', () => {
  const list = prepare([event({ coordinates: HERE, date: '2023-01-01' }), event({ coordinates: NEARBY, type: 'operation' }),
    event({ coordinates: ELSEWHERE }), event({ area: HERE, name: 'Sometown' })]);
  const { marked, data } = logic.marks(list, KEYS);
  const by = Object.fromEntries(data.features.map(f => [f.properties.mark + '@' + f.properties.slot, f.properties]));
  assert.deepEqual(Object.keys(by).sort(), ['mk-area-0.1.0.0@1', 'mk-coordinates-0.1.0.0@0', 'mk-coordinates-1.1.0.0@0']);
  const pair = by['mk-coordinates-1.1.0.0@0'];
  assert.equal(pair.count, 2);
  assert.deepEqual(ids(marked.get(pair.id).events), [list[1].id, list[0].id]);     // newest first
});

test('a mark with an operation is over one without, then the mark of more events', () => {
  const list = prepare([event({ coordinates: HERE, type: 'operation' }),
    event({ coordinates: ELSEWHERE }), event({ coordinates: ELSEWHERE }), event({ coordinates: ELSEWHERE, type: 'meeting' }),
    event({ coordinates: FAR_AWAY }), event({ coordinates: [44.0, -100.0], type: 'meeting' })]);
  const order = Object.fromEntries(logic.marks(list, KEYS).data.features.map(f => [f.properties.mark, f.properties.order]));
  const oneOperation = order['mk-coordinates-1.0.0.0'], threeFromTraining = order['mk-coordinates-0.2.0.1'];
  const oneTraining = order['mk-coordinates-0.1.0.0'], oneMeeting = order['mk-coordinates-0.0.0.1'];
  assert.ok(oneOperation > threeFromTraining && threeFromTraining > oneTraining && oneTraining > oneMeeting);
});

test('the address holds only the filters that are set, and reads back the same', () => {
  const events = prepare([event({ coordinates: HERE })]);
  assert.equal(logic.address(filters({}), KEYS).toString(), '');
  assert.equal(logic.filtered(filters({ inView: true }), KEYS), false);
  const set = filters({ types: new Set(['operation', 'meeting']), tag: 'Rock', time: new Set(['logged', 'none']), year: 'between',
    from: '2020-01-01', names: 'ann zed', among: new Set(['guest']), search: 'rock', leaders: 'bob',
    wheres: new Set(['coordinates']), place: { where: 'coordinates', at: HERE, name: '' }, inView: true });
  assert.equal(logic.filtered(set, KEYS), true);
  const query = logic.address(set, KEYS).toString();
  assert.deepEqual(logic.readAddress('?' + query, KEYS, events, ['Rock']), set);
  assert.deepEqual(['?tag=', '?tag=Sand', ''].map(q => logic.readAddress(q, KEYS, events, ['Rock']).tag), ['', null, null]);
  assert.deepEqual(logic.readAddress('?types=operation,nonsense&where=moon', KEYS, events).types, new Set(['operation']));
  const odd = logic.readAddress('?years=1066&place=coordinates:.,.&from=soon', KEYS, events);
  assert.deepEqual([odd.year, odd.place, odd.from], ['', null, '']);
});

test('the note counts the events each way they are placed', () => {
  const list = prepare([event({ coordinates: HERE }), event({ coordinates: ELSEWHERE }), event({ online: true }), event()]);
  assert.equal(logic.noteText(list), '4 events: 2 coordinates, 1 no location, 1 virtual.');
  assert.equal(logic.noteText(list.slice(0, 1), 4), '1 of 4 events in view: 1 coordinates.');
  assert.equal(logic.noteText([]), '0 events.');
});
