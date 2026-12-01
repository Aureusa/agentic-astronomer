---
name: inspect-cutouts
description: Use when the user asks to inspect, check, vet, clean or flag a set of cutouts (a batch folder, a training set, target-cutouts output), or asks why an image looks wrong. Combines mechanical checks with looking at the images, and writes a flags file.
---

# Inspecting cutouts

Two passes: numbers first (cheap, catches most problems), then the eye (catches what
numbers miss). Always write the result to a file next to the cutouts.

## 1. Mechanical checks

```bash
python scripts/cutout_qc.py <folder>
```

Writes `<folder>/qc.csv` with, per cutout: NaN fraction, fraction of pixels exactly 0
(Euclid MER mosaics set saturated cores to 0), peak signal-to-noise, offset of the image
centre from the requested position, pixel scale, image kind, duplicates, the area of the
largest source, and suggested flags (`missing_data`, `saturated`, `truncated`,
`wrong_position`, `duplicate`, `no_source`, `stack`). For blank-sky cutouts add `--blank`:
it flags `not_blank` (a bright or dominant source) instead of `no_source`. Read its
summary line; open `qc.csv` with `preview_table` if needed.

## 2. Look at the images

Use the `quicklook` tool with `show_to_agent=True` on the folder (it returns a labelled
mosaic, 100 per page; use `sample` for large folders and look at several pages if the
user wants everything checked). The labels are the file names / IDs.

Look for what the numbers miss:

- satellite or asteroid trails, cosmic-ray streaks,
- diffraction spikes or halos from a bright star just outside the cutout,
- ghosts and reflections, scattered light, odd background gradients or patchwork
  (see [reference/artefacts.md](reference/artefacts.md)),
- blends: the target overlaps another bright source,
- the target is not where expected (off-centre, or nothing visible),
- for the user's study (see below): whatever makes a cutout useless for that purpose.

The default asinh stretch shows faint structure; use `stretch="linear"` to judge bright
cores and saturation. If a tile is ambiguous, quick-look that single file.

## 3. Write the flags file

Write `<folder>/flags.csv` with columns `id,flag,reason` (one row per problem; `id` as in
the manifest / file name without `.fits`). Use the qc flags plus visual ones (`trail`,
`bright_neighbour`, `artefact`, `blend`, `background`, `other`). Only flag what makes a
cutout unusable or doubtful; say in the answer how many were flagged, by category, and
how many look fine.

Report: counts per category, the IDs of the worst cases, and the path to `flags.csv`.
Do not delete or move cutouts unless the user asks.

## Study-specific checks

The right flags depend on what the cutouts are for. If the user names a study, apply its
criteria too and say so. Read the matching reference first:

| Study | Reference |
|---|---|
| galaxy cutouts for self-supervised pretraining (BYOL etc.) on Euclid | [reference/euclid-byol.md](reference/euclid-byol.md) |
| blank sky for injecting simulated objects (e.g. merger fine-tuning sets) | [reference/blank-fields.md](reference/blank-fields.md) |

Both write `keep.csv` (the cutouts that passed) next to `flags.csv`. Otherwise, general
guidance:

- **Machine learning / training sets:** flag anything that would teach the model artefacts:
  saturation, trails, truncation, missing data, duplicates (leak between splits).
- **Morphology / mergers:** flag blends with unrelated bright sources and cutouts too small
  to contain the whole object; keep faint tidal features (do not over-flag low surface
  brightness).
- **Strong lenses:** keep bright central galaxies (that is the lens); flag saturated cores
  that hide the arc region, and trails crossing the centre.
- **Photometry:** any saturation, missing data or background problem is a flag.

Add a reference file under `reference/` (and a row above) for a study with specific
criteria.

## Pitfalls

- A black core with spikes is saturation (pixels set to 0), not a missing-data hole.
- Many "no_source" cutouts in a galaxy sample usually means the wrong position or band,
  not empty sky: check `offset_arcsec` and the band first.
- Patchwork backgrounds in Euclid cutouts come from observation stacks (no MER mosaic),
  not from our tools; read the cutout's notes / provenance.
