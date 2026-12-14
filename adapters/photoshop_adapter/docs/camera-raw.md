# Camera Raw filter via scripting

`camera_raw_bridge.py acr` (experimental) runs, inside Photoshop:

```js
executeAction(stringIDToTypeID("newPlacedLayer"), undefined, DialogModes.NO);      // Smart Object (first call only)
var d = new ActionDescriptor();
d.putDouble(stringIDToTypeID("exposure2012"), 0.35);
d.putInteger(stringIDToTypeID("contrast2012"), 12);
executeAction(stringIDToTypeID("Adobe Camera Raw Filter"), d, DialogModes.NO);
```

Descriptor keys are the develop setting names with a lower-case first letter (`Exposure2012` -> `exposure2012`,
`HueAdjustmentRed` -> `hueAdjustmentRed`, `PostCropVignetteAmount` -> `postCropVignetteAmount`). Exposure and sharpen radius are decimals; everything else is an integer.

**Status: does not work on Photoshop 28.0.1.** Tested on a live Photoshop 28.0.1: the call returns without error and the image does not change
(Exposure +0.30 and +1.0 both left the mean luminance at 90.67). `camera_raw_bridge.py adjust` is the working route (Exposure / Curves / Vibrance
adjustment layers, verified on the same Photoshop: Exposure +0.30 took the mean from 90.67 to 98.97), and it is the default for `style apply`.
The generated ExtendScript is executed by node against a fake Photoshop DOM in `tests/`, which proves
syntax and control flow but not that Photoshop accepts these keys. The bridge therefore reports mean luminance before and after and warns when tone settings did not move it.

## If you want to fix the filter route

The filter takes keys other than the develop-setting names above (those are silently ignored). To find the real ones:

1. Record the real call: Actions panel > New Action > Record, then Filter > Camera Raw Filter, move a slider, OK, Stop, and Save Actions to an `.atn`
   (the keys are readable with `strings`), or use Adobe's ScriptListener plug-in where it still runs.
2. Read the descriptor keys and value types it logs. Either send a working script with `camera_raw_bridge.py eval --stdin`, or fix `desc_key()` /
   `DECIMAL_KEYS` in `camera_raw_bridge.py`.
3. Tell the user what differed, so the docs and tests can be corrected.

## Where the user's style comes from

Camera Raw writes its settings into XMP: `.xmp` sidecars beside raw files, and inside DNG / JPEG / TIFF. `style learn` parses the `crs:` attributes there
(`crs:Exposure2012="+0.40"`, ...). A document edited with the Camera Raw *filter* in Photoshop keeps those settings inside the PSD's smart-filter data, not in XMP,
so it cannot be learned this way.
