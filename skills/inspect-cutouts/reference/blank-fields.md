# Study: blank-sky cutouts as backgrounds for injected simulations (any survey)

Use when the user wants empty sky patches to inject simulated galaxies or mergers into
(e.g. fine-tuning data for a pretrained model), or asks to check such a set.

## What the set is for

Real Euclid noise, PSF-scale texture and faint background, without anything that would
compete with the injected object. Every cutout is either used or not: there is **no
borderline class**. **Every simulated object gets its own background:** no two blank
cutouts of a project may share sky, including cutouts made in earlier sessions.

## 1. Finding positions

Use `cutout-dataset`'s `scripts/find_empty_positions.py`. It keeps each position clear of
every catalogued source brighter than the limit, by the cutout's half-diagonal plus that
source's own size (so large galaxies and star halos stay out):

```bash
python find_empty_positions.py --archive euclid-dr1 --centre "61.24 -48.42" \
    --field-arcmin 20 --size 22.4 --n 16 --mag-limit 24 \
    --registry <project folder>/blank_registry.csv
```

- **Always pass `--registry`**, one file per project (ask the user where the project's
  data lives if unclear; keep it next to the blank cutouts, not in a temp folder). New
  positions avoid every earlier one (no shared pixels at any rotation) and are appended,
  with IDs continuing (`empty_0001`, ...). Never delete or rewrite the registry. Rejected
  cutouts stay in it too: their sky is used up.
- Size: the model's input size, e.g. 224 px = 22.4" (0.1"/px). Ask if not given.
- `--mag-limit 24` (VIS segmentation magnitude) leaves faint galaxies in, which is fine.
  If too few positions are found, use more fields before loosening the limit to 23
  (which lets brighter galaxies in).
- One 20' field gives roughly 25-30 non-overlapping 22.4" positions at VIS < 24. For more,
  run again with other `--centre`s (same registry), spread over the survey so the
  backgrounds are not all from one patch of sky.

Other surveys work the same way: pass the imaging archive (`hips2fits`, `mast`) as
`--archive`; positions are then kept clear of Gaia stars (with halo radii), and
`--mag-limit 21` uses every Gaia source. Gaia misses faint galaxies, so the pixel check
below matters more there.

For Euclid, make VIS cutouts (and NISP, if wanted: MER NISP is on the same 0.1"/px grid, so no
rebinning) with `start_batch_cutouts` on the CSV.

## 2. Hard rejects

From `cutout_qc.py <folder> --blank`:

| Flag | Why |
|---|---|
| `not_blank` | the largest source covers > 5 % of the cutout, or the peak is > 100 sigma: a bright star or a galaxy that dominates. Tune with `--max-source-fraction` / `--max-peak-snr`; `largest_source_fraction` is in qc.csv |
| `saturated` | saturated star core in the cutout |
| `stack`, `missing_data`, `truncated`, `duplicate` | not usable as a uniform background |

`no_source` is not a flag here: empty is the goal.

From looking at the images (asinh stretch, which shows faint light):

| Flag | What you see |
|---|---|
| `bright_neighbour` | halo, ghost or diffraction spikes from a star outside the cutout |
| `artefact` | trails, stripes, cosmic-ray residuals, background steps or gradients |

## 3. Keep

Faint galaxies are fine **as long as they do not dominate the cutout**: a few small
smudges are what real sky looks like. Do not reject a cutout for faint sources alone.

## 4. Output

The user wants the blank cutouts. Write `flags.csv` (rejects) and `keep.csv` (`id` of
every cutout that passed), and report: the registry path and its total, fields used,
size, band, magnitude limit, how many positions, rejected by flag, kept. Say that "blank" means nothing catalogued brighter
than the limit and nothing dominant in the pixels; faint sources remain.
