// The base map under the event map's marks (reports/event-map.html), as main.lib.basemap describes it from
// the EVENT_MAP_TILES setting. js/event-map.js asks only for EventMapBase.load(base): a promise of the sources
// and layers drawn under its marks. A new kind of base map, such as map files kept with the site or a service's vector
// style, is added to KINDS here and in main.lib.basemap.
window.EventMapBase = (function () {
'use strict';

// openstreetmap.org's land, under the map while it loads, or alone with no base map.
const background = { id: 'background', type: 'background', paint: { 'background-color': '#f2efe9' } };

const KINDS = {
  // A map service's images, such as openstreetmap.org's.
  images(base) {
    return { sources: { base: { type: 'raster', tiles: [base.url], tileSize: 256, attribution: base.attribution } },
             layers: [background, { id: 'base', type: 'raster', source: 'base' }] };
  },
};

return {
  // `base` as main.lib.basemap gives it, or null for none. A base map that cannot be loaded leaves the marks
  // on a blank background.
  load(base) {
    const blank = () => ({ sources: {}, layers: [background] });
    if (!base) return Promise.resolve(blank());
    return Promise.resolve().then(() => KINDS[base.kind](base)).catch(error => {
      console.error('The base map could not be loaded:', error);
      return blank();
    });
  },
};
})();
