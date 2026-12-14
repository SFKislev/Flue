# Camera Raw filter via scripting

`camera_raw_bridge.py acr` runs, inside Photoshop (keys recorded from a live Photoshop 28.0.1):

```js
executeAction(stringIDToTypeID("newPlacedLayer"), undefined, DialogModes.NO);      // Smart Object (first call only)
var d = new ActionDescriptor();
d.putString(charIDToTypeID("CrVe"), "19.0.1");        // required header
d.putInteger(charIDToTypeID("PrVN"), 6);
d.putInteger(charIDToTypeID("PrVe"), 251658240);
d.putDouble(charIDToTypeID("Ex12"), 0.35);            // Exposure2012 (decimal)
d.putInteger(charIDToTypeID("Cr12"), 12);             // Contrast2012
executeAction(stringIDToTypeID("Adobe Camera Raw Filter"), d, DialogModes.NO);
```

The filter takes 4-character charIDs, **not** develop-setting names (`exposure2012` etc. silently do nothing).

| Setting | charID | Type |
|---|---|---|
| Exposure2012 | `Ex12` | double |
| Contrast2012 | `Cr12` | integer |
| Highlights2012 | `Hi12` | integer |
| Shadows2012 | `Sh12` | integer |
| Whites2012 | `Wh12` | integer |
| Blacks2012 | `Bk12` | integer |
| Vibrance | `Vibr` | integer |

**Status:** these seven were recorded from an Actions-panel recording; `Ex12` (+1.5) was confirmed to brighten a test image (pixel 90 -> 171). Any other setting is
not applied: `acr` returns it in `unsupported`. To add one, record it the same way (Actions panel > Record > Filter > Camera Raw Filter > Save, then read the
4-char keys out of the `.atn`, or use ScriptListener) and add it to `ACR_KEYS` in `camera_raw_bridge.py`.

## If the filter does nothing in a real Photoshop

1. Record the real call with Adobe's ScriptListener plug-in (it logs the ActionDescriptor code of everything you do in the UI), while moving a few
   sliders in Filter > Camera Raw Filter.
2. Read the descriptor keys and value types it logs. Either send a working script with `camera_raw_bridge.py eval --stdin`, or fix `desc_key()` /
   `DECIMAL_KEYS` in `camera_raw_bridge.py`.
3. Tell the user what differed, so the docs and tests can be corrected.

## Where the user's style comes from

Camera Raw writes its settings into XMP: `.xmp` sidecars beside raw files, and inside DNG / JPEG / TIFF. `style learn` parses the `crs:` attributes there
(`crs:Exposure2012="+0.40"`, ...). A document edited with the Camera Raw *filter* in Photoshop keeps those settings inside the PSD's smart-filter data, not in XMP,
so it cannot be learned this way.
