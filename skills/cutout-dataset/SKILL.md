---
name: cutout-dataset
description: Use when the user wants many cutouts at once - from a source list file or URL, from a catalogue selection ("the 100 brightest sources", "300 galaxies in EDF-South"), a training set for machine learning, or empty / blank-sky cutouts. Covers selecting sources, running the batch job, checking the result, sky-region splits and empty fields.
---

# Building a set of cutouts

For more than ~20 cutouts, never loop over `get_cutout`: build a source table, run one
`start_batch_cutouts` job, wait with `job_status(job_id, wait_s=120)`, then check the
manifest. Write any analysis as a script and run it (the library is importable:
`from agentic_astronomer...`); do not do numerical work by hand.

## 1. Decide and state the choices

Before querying, decide (and tell the user in the answer):

- **archive and band** (Euclid DR1 VIS by default for Euclid work; say why),
- **cutout size** in arcsec (for N pixels: N x pixel scale; Euclid VIS/NISP mosaics are
  0.1"/px, so 64 px = 6.4"),
- **what the sample is**: which table, which cuts, which column defines "bright".

If the request is ambiguous ("brightest", "empty"), pick a reasonable definition, say it,
and offer to change it. Do not stop to ask unless the choice changes the whole result.

## 2. Select the sources

From a user's file or URL: pass it straight to `start_batch_cutouts`; if the tool says it
found only one coordinate column, pass `ra_col` / `dec_col` (it lists the columns).

From a catalogue: use `run_query` (ADQL) and pass the saved table as the source list.
Read [reference/euclid-dr1-catalogue.md](reference/euclid-dr1-catalogue.md) first for
Euclid: table names, columns, and two traps:

- **Quality cuts are not optional.** Always `spurious_flag = 0`. For galaxies add
  `point_like_prob BETWEEN 0 AND 0.5`; for stars `BETWEEN 0.9 AND 1` (it is NaN for
  NIR-only detections, hence the bounds). `det_quality_flag = 0` gives a clean photometric
  sample but removes most bright sources (their detection flags are set); use it when
  clean photometry matters and say what it cost.
- **NaN fluxes sort first and pass `> 0`** in the ESA TAP service. Always bound the column:
  `flux_vis_psf BETWEEN 0 AND 1000000000`, never just `> 0` or `IS NOT NULL`. ESA's parser
  also rejects `1e9`-style literals; write `1000000000` or `1.0E9`.
- Sorting the whole 888 M-row Wide Survey table works but is slow; restricting to an area
  (`CONTAINS(POINT(...), CIRCLE(...))`) is faster and often what the user means.

Check the table with `preview_table` (are the values finite and plausible?) before
starting the batch.

## 3. Run and check the batch

1. `start_batch_cutouts(sources=<table>, archive=..., band=..., size_arcsec=...,
   id_col=...)`; give a `name` so the folder is easy to find.
2. `job_status(job_id, wait_s=120)` until `state` is `done` (repeat the call; never sleep).
3. Read the counts: `ok`, `exists` (resumed), `outside` (not in the footprint, no request
   made), `failed` (see `error` in `manifest.csv`). Re-running the same batch retries only
   the failed ones; do that once if there are failures.
4. Report: folder, counts, what was skipped and why, cutout size and band, and
   `citations(<folder>)` for the acknowledgement.

## 4. Training sets: split by sky region

Neighbouring objects share background, artefacts and sometimes the same pixels, so a
random split leaks. Split by sky region:

```bash
python scripts/split_by_sky.py <batch>/manifest.csv --fractions 0.7 0.15 0.15 --cell-arcmin 10
```

It assigns whole sky cells (equal-area-ish, `--cell-arcmin` on a side) to train /
validation / test, writes `split.csv` next to the manifest (id, ra, dec, cell, split) and
prints the counts and a leakage check. Use cells larger than the cutout size and than
the typical clustering scale you care about.

Keep the FITS files raw: normalisation (asinh, per-image scaling, clipping) belongs in the
user's training pipeline; mention the units (`BUNIT` / provenance) instead.

## 5. Empty (blank-sky) cutouts

"Empty" = no catalogued source brighter than a limit inside the cutout. Use the script,
which does the whole procedure and verifies the result:

```bash
python scripts/find_empty_positions.py --archive euclid-dr1 --centre "61.24 -48.42" \
    --field-arcmin 20 --size 10 --n 10 --mag-limit 25 --out empty_positions.csv
```

It fetches the catalogue in the field (Euclid MER for Euclid fields; Gaia elsewhere),
estimates the typical source separation (about 1/sqrt(density)), puts a grid over the
field, keeps points whose nearest catalogued source is farther than the cutout's
half-diagonal, inside the footprint and away from the field edge, picks the best `n` that
are at least two cutout sizes apart, and writes them. Then run a batch on that CSV.
State the size, band and magnitude limit in the answer: "empty" only means "nothing
catalogued brighter than X".

## Pitfalls

- Cutouts are only as good as the archive: `outside` is not an error; `failed` with
  "wrong position" means the service returned another position and the file was discarded
  (retry).
- A cutout size larger than the archive limit is refused (Euclid 600"); ask for less or
  use hips2fits for wide views.
- Do not write results to `/tmp` or the session scratch directory; leave `out_dir` unset.
