// Runs generated ExtendScript (ES3) against a tiny fake Photoshop DOM and prints {result, calls}.
// usage: node jsx_runner.js <scenario.json>   (script on stdin)
const vm = require('vm');
const fs = require('fs');

const scenario = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const script = fs.readFileSync(0, 'utf8');
const calls = [];
const log = (name, detail) => calls.push(detail === undefined ? { name } : { name, ...detail });

let level = scenario.meanLevel === undefined ? 100 : scenario.meanLevel;
const existing = new Set(scenario.existingFiles || []);

function makeDoc(name, w, h) {
  const doc = {
    name, mode: 'DocumentMode.RGB', bitsPerChannel: scenario.bits || 'BitsPerChannelType.EIGHT', layers: [],
    get width() { return { as: () => doc._w }; }, get height() { return { as: () => doc._h }; }, _w: w, _h: h,
    colorProfileName: 'sRGB IEC61966-2.1',
    fullName: { fsName: '/photos/' + name },
    get histogram() { if (scenario.noHistogram) throw new Error('no histogram'); const a = new Array(256).fill(0); a[Math.round(level)] = 1000; return a; },
    duplicate(n, merged) { log('duplicate', { docName: n, merged }); const d = makeDoc(n, doc._w, doc._h); d.isDup = true; app.activeDocument = d; return d; },
    resizeImage(w2, h2) { log('resizeImage', { w: w2.as(), h: h2.as() }); doc._w = w2.as(); doc._h = h2.as(); },
    rotateCanvas(deg) {
      log('rotateCanvas', { deg });
      const t = Math.abs(deg) * Math.PI / 180;
      const nw = doc._w * Math.cos(t) + doc._h * Math.sin(t), nh = doc._w * Math.sin(t) + doc._h * Math.cos(t);
      doc._w = Math.round(nw); doc._h = Math.round(nh);
    },
    crop(b) { log('crop', { bounds: b, units: app.preferences.rulerUnits }); doc._w = b[2] - b[0]; doc._h = b[3] - b[1]; },
    saveAs(f, o, asCopy, ext) { log('saveAs', { path: f.fsName, options: o.kind, asCopy, quality: o.quality, layers: o.layers }); },
    close(opt) { log('close', { save: String(opt), isDup: !!doc.isDup }); },
    selection: {
      select(pts, type, feather, aa) { log('select', { points: pts.length, type, feather, aa, box: [Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))] }); },
      deselect() { log('deselect'); },
      invert() { log('invertSelection'); },
    },
    suspendHistory(label, code) { log('suspendHistory', { label }); vm.runInContext(code, ctx); },
  };
  const bg = makeLayer(doc, 'Background', scenario.layerKind || 'LayerKind.NORMAL');
  doc.layers.push(bg);
  doc.activeLayer = bg;
  for (const n of (scenario.existingLayers || [])) doc.layers.push(makeLayer(doc, n, 'LayerKind.NORMAL'));
  return doc;
}

function makeLayer(doc, name, kind) {
  return { name, kind, applyUnSharpMask(a, r, t) { log('applyUnSharpMask', { layer: this.name, amount: a, radius: r, threshold: t }); }, remove() { log('removeLayer', { layer: this.name }); doc.layers.splice(doc.layers.indexOf(this), 1); } };
}

const mainDoc = makeDoc('IMG_0001.tif', 6000, 4000);
const app = {
  name: 'Adobe Photoshop', version: '28.0.1',
  documents: { length: scenario.noDocument ? 0 : 1 },
  activeDocument: mainDoc,
  preferences: { rulerUnits: 'Units.POINTS' },
  open(f, o) { log('open', { path: f.fsName, rawOptions: o ? o.settings : null }); },
};

class File {
  constructor(p) { this.fsName = p; this.exists = existing.has(p); this.parent = { create() { log('mkdir', { path: p }); } }; }
}
class ActionDescriptor {
  constructor() { this.items = []; }
  putInteger(k, v) { this.items.push(['int', k, v]); }
  putDouble(k, v) { this.items.push(['double', k, v]); }
  putString(k, v) { this.items.push(['string', k, v]); }
  putBoolean(k, v) { this.items.push(['bool', k, v]); }
  putReference(k, v) { this.items.push(['ref', k, v.items]); }
  putObject(k, t, v) { this.items.push(['object', k, t, v.items]); }
  putList(k, v) { this.items.push(['list', k, v.items]); }
  putEnumerated(k, t, v) { this.items.push(['enum', k, t, v]); }
  putClass(k, v) { this.items.push(['class', k, v]); }
}
class ActionList {
  constructor() { this.items = []; }
  putInteger(v) { this.items.push(v); }
  putObject(t, v) { this.items.push([t, v.items]); }
}
class ActionReference {
  constructor() { this.items = []; }
  putClass(c) { this.items.push(['class', c]); }
  putEnumerated(a, b, c) { this.items.push(['enum', a, b, c]); }
}
const options = (kind, init) => function () { this.kind = kind; Object.assign(this, init || {}); };

const sandbox = {
  app, File, ActionDescriptor, ActionList, ActionReference,
  stringIDToTypeID: (s) => s,
  charIDToTypeID: (s) => 'c:' + s,
  executeAction(id, desc) {
    log('executeAction', { id, items: desc ? desc.items : null });
    if (id === 'c:Mk  ' && desc.items.some((i) => i[1] === 'c:Nw  ')) { log('addMask'); return; }
    if (id === 'c:Mk  ') {
      const doc = app.activeDocument;
      const layer = makeLayer(doc, 'Adjustment Layer', 'LayerKind.NORMAL');
      doc.layers.unshift(layer);
      doc.activeLayer = layer;
      const typeObj = desc.items.find((i) => i[1] === 'c:Usng')[3].find((i) => i[1] === 'c:Type');
      const body = typeObj[3];
      const find = (k) => (body.find((i) => i[1] === k) || [])[2];
      if (typeObj[2] === 'exposure') level += 30 * find('c:Exps');
      if (typeObj[2] === 'c:Crvs') {
        const pts = body.find((i) => i[1] === 'c:Adjs')[2][0][1].find((i) => i[1] === 'c:Crv ')[2];
        const mid = pts.map((p) => ({ x: p[1].find((i) => i[1] === 'c:Hrzn')[2], y: p[1].find((i) => i[1] === 'c:Vrtc')[2] })).find((p) => p.x === 64);
        if (mid) level += mid.y - 64;
      }
    }
    if (id === 'mergeVisible') {
      const doc = app.activeDocument;
      const layer = makeLayer(doc, 'Layer 1', 'LayerKind.NORMAL');
      doc.layers.unshift(layer);
      doc.activeLayer = layer;
    }
    if (id === 'newPlacedLayer') app.activeDocument.activeLayer.kind = 'LayerKind.SMARTOBJECT';
    if (id === 'Adobe Camera Raw Filter' && !scenario.acrNoEffect) level += scenario.acrShift === undefined ? 12 : scenario.acrShift;
  },
  DialogModes: { NO: 'NO' },
  SelectionType: { REPLACE: 'REPLACE', EXTEND: 'EXTEND' },
  Units: { PIXELS: 'Units.PIXELS' },
  LayerKind: { SMARTOBJECT: 'LayerKind.SMARTOBJECT', NORMAL: 'LayerKind.NORMAL' },
  BitsPerChannelType: { EIGHT: 'BitsPerChannelType.EIGHT', SIXTEEN: 'BitsPerChannelType.SIXTEEN' },
  SaveOptions: { DONOTSAVECHANGES: 'DONOTSAVECHANGES' },
  Extension: { LOWERCASE: 'LOWERCASE' },
  ResampleMethod: { BICUBIC: 'BICUBIC' },
  UnitValue: (n, u) => ({ as: () => n, unit: u }),
  JPEGSaveOptions: options('jpeg'),
  PhotoshopSaveOptions: options('psd'),
  TiffSaveOptions: options('tiff'),
  TIFFEncoding: { NONE: 'NONE' },
  CameraRAWOpenOptions: options('raw'),
  CameraRAWSettingsType: { CAMERA: 'CAMERA', CUSTOM: 'CUSTOM' },
};
const ctx = vm.createContext(sandbox);
let result;
try {
  result = vm.runInContext(script, ctx);
} catch (e) {
  result = 'THROWN: ' + e.message;
}
process.stdout.write(JSON.stringify({ result, calls }));
