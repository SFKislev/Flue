# Develop settings known to the adapter

Names are Lightroom Classic develop settings (Process Version 2012 and later) as returned by `photo:getDevelopSettings()`.
`get --keys <group>` selects a group; `get --keys all` returns everything the installed Lightroom reports.
Ranges below are enforced by `dev` (values outside are clamped and listed in `clamped`).

| Group | Keys | Range |
| --- | --- | --- |
| tone | Exposure2012 | -5..5 |
|  | Contrast2012 Highlights2012 Shadows2012 Whites2012 Blacks2012 | -100..100 |
| presence | Texture Clarity2012 Dehaze Vibrance Saturation | -100..100 |
| wb | Temperature (K for raw), Tint | 2000..50000, -150..150 |
| hsl | HueAdjustment/SaturationAdjustment/LuminanceAdjustment + Red Orange Yellow Green Aqua Blue Purple Magenta | -100..100 |
| grading | SplitToning{Shadow,Highlight}{Hue,Saturation}, SplitToningBalance, ColorGrade* | see Lightroom |
| detail | Sharpness (0..150), SharpenRadius, SharpenDetail, SharpenEdgeMasking, LuminanceSmoothing, ColorNoiseReduction* | 0..100 |
| effects | PostCropVignette*, GrainAmount GrainSize GrainFrequency | 0..100 (Roundness -100..100) |
| crop | CropLeft CropRight CropTop CropBottom (0..1), CropAngle (degrees) | not clamped |

A photo counts as **edited** when any of tone / presence / hsl / grading keys, `PostCropVignetteAmount` or `GrainAmount` is non-zero.
Keys the adapter does not know can still be set with `dev Key=value`; they are passed to Lightroom unclamped, and Lightroom decides.

## Sources

- Lightroom Classic SDK guide and API reference (Adobe Developer, "Lightroom Classic SDK"): `LrCatalog`, `LrPhoto`
  (`getDevelopSettings`, `applyDevelopSettings`, `requestJpegThumbnail`), `LrExportSession`, `LrHttp`, `LrTasks`.
- Key names were written from the Lightroom develop-settings vocabulary and have not been checked against every Lightroom
  version: use `get --keys all` on a real photo to confirm.
