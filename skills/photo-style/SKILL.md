---
name: Photo Style
description: Learn, show, refine and apply the user's own photo-editing style from the photos they already edited in Lightroom Classic, so every edit an agent makes looks like theirs. Use when asked to find out my style, edit like me, or match my look.
---
A workflow for finding out **how this user edits** and reusing it. It uses `lightroom_bridge.py style ...` (see `adapters/lightroom_adapter/APP.md`). Read the `Lightroom` skill (`../lightroom/SKILL.md`) for setup.

## When to use
- "Find out my style", "edit like me", "match my look", "learn from my edits".
- Before any stylistic edit when no profile exists yet (`LB style show` fails with "No style profile").
- When the user says the results do not look like them: refine the profile instead of guessing.

## Learn
Best source: photos the user *chose to finish and rated highly*. The default is every **edited** photo in the catalog rated 4+ stars.

```bash
LB style learn                                    # edited, rated >= 4, whole catalog
LB style learn --min-rating 0 --scope selected    # exactly the photos they selected
LB style learn --scope collection:"Portfolio" --name portfolio
LB style learn --pick pick --name picks
```

Ask which source they trust if it is unclear. Several named profiles are allowed (wedding vs. street vs. black-and-white). Needs roughly 20+ edited photos to be representative; with fewer, say so and call the result tentative. If nothing matches, ask for a collection of their best edits. Never invent a style.

## Show it back and check it
```bash
LB style show            # summary, sample size, notes
LB style show --full     # median / quartiles / how often each setting is used
```
Read the `summary` to the user in plain photographic terms (e.g. "you pull highlights down about 40, lift shadows 30, add a little vibrance, and rarely use clarity") and ask whether it sounds like them. Add corrections with `LB style note "text"` (e.g. "never crush blacks", "skin stays warm"); notes are kept with the profile and must be honoured when editing.

## Apply
```bash
LB style apply --dry-run                # show the settings; change nothing
LB style apply ID... --strength 0.8     # set the user's typical values, scaled
LB style apply --only tone,presence     # only some groups
```
- It sets tone (contrast, highlights, shadows, whites, blacks), presence, HSL, grading, detail and effects.
- It never sets white balance, and not exposure unless `--with-exposure`: both depend on the scene. Set them for each photo yourself.
- Settings the user rarely uses (<25% of learned photos) or whose median is 0 are skipped.
- Look at a `shot` afterwards. A style is a starting point, not a filter: adjust to the photo.

## Refine
Re-run `learn` when the user has edited more, or with a different source. A shift in the `summary` between runs is worth telling the user about.
