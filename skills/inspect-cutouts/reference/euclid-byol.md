# Study: galaxy cutouts for self-supervised pretraining (Euclid, BYOL-style)

Use when the user builds or checks a set of Euclid galaxy cutouts to pretrain an
image model (BYOL, SimCLR, a foundation model) on Wide Survey data.

## What the set is for

Fixed-size galaxy cutouts as model input, one or several bands. Every cutout is either
used or not: there is **no borderline class**. Anything that passes the checks below is
kept, however odd the galaxy looks (mergers, edge-on discs, irregulars are wanted).

## 1. Selection comes first (catalogue, not pixels)

The galaxies must be bright or extended enough to show structure. Use the cuts of
Walmsley et al. 2025 (Euclid Q1 visual morphology, arXiv:2503.15310, Sect. 2.1), which
decided what Galaxy Zoo volunteers were shown:

- `segmentation_area > 1200` px, **or** `I_E < 20.5` and `segmentation_area > 200` px;
  their extended ("dynamic") catalogue lowers 1200 to **700** px,
- `vis_det = 1`, `spurious_prob < 0.2`, no Gaia match (`gaia_id IS NULL`, removes stars).

`I_E` is the segmentation magnitude: `flux_segmentation > 22.909` microJy. The ADQL is in
[../../cutout-dataset/reference/euclid-dr1-catalogue.md](../../cutout-dataset/reference/euclid-dr1-catalogue.md)
("Galaxies with resolvable morphology"). Near EDF-S these cuts keep ~4,000 galaxies per
deg² (1200 px) or ~7,800 (700 px): restrict to an area or a list of tiles and say how
many you got. Gaia misses saturated stars; also drop objects with
`mumax_minus_mag < -2.6` (the stellar locus) and, if the user wants clean images,
`det_quality_flag` bits 128 or 256 (near a saturated star / ghost). Apply bit tests after
the query (in the script), not in ADQL.

Say which variant (1200 or 700 px) you used; default to 1200 px if the user does not say.

## 2. Cutouts

- Size: ask for the model's input size in pixels if not given; a common choice is
  224 px = 22.4" (MER mosaics are 0.1"/px). Request that size in arcsec; the service
  rounds to ±1 px, so the user's pipeline crops to the exact size.
- Bands: VIS, and NISP Y/J/H if wanted, as separate batches with the same source list
  and size. **No rebinning is needed** for MER cutouts: NISP mosaics are resampled to the
  same 0.1"/px grid as VIS (check `pixel_scale_arcsec` in qc.csv). Only observation-stack
  cutouts keep the native NISP 0.3"/px, and those are rejected anyway (below).
- Keep the FITS raw; stretch and normalisation belong to the training pipeline.

## 3. Hard rejects

From `cutout_qc.py` (default mode):

| Flag | Why it is a reject here |
|---|---|
| `saturated` | a saturated star in the cutout (MER sets its core to 0) hides part of the field |
| `stack` | not a MER mosaic: patchwork background, different pixel scale in NISP |
| `missing_data`, `truncated` | holes or a cut edge teach the model the footprint, not galaxies |
| `wrong_position`, `no_source` | the galaxy is not at the centre |
| `duplicate` | leaks between train / validation / test |

From looking at the images:

| Flag | What you see |
|---|---|
| `bright_neighbour` | a bright star's halo or diffraction spikes reach across the galaxy |
| `artefact` | data-reduction problems: stripes, ghosts, residual cosmic rays, satellite trails over the galaxy, odd background steps. These are in ESA's data, not our tools; say so |

Nothing else is a reject: blends with faint neighbours, companions, low surface
brightness features and unusual shapes stay.

## 4. How to look

`quicklook` with the default asinh stretch (closest to the Galaxy Zoo Euclid
greyscale, which is an arcsinh stretch after a 99.85th-percentile clip). Use
`stretch="linear"` only to confirm saturation. Look at VIS; NISP only if the set is
multi-band. Colour (VIS/Y composite) previews are not available yet.

## 5. Output

The user wants the passing cutouts. Write `flags.csv` (rejects, as in SKILL.md) and
`keep.csv` (`id` of every cutout that passed), and report: selection used, how many
selected, how many cutouts made, rejected by flag, kept. Move or copy files only if the
user asks.
