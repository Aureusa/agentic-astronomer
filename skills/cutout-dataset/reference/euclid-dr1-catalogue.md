# Euclid DR1 MER catalogue: what to query

Checked against the ESA archive's TAP_SCHEMA on 2026-11-30 (DR1-Foundation).

## Tables

| Table | What | Rows |
|---|---|---|
| `dr1.mer_catalogue_wide_survey` | Wide Survey (the default for most work) | 888 M |
| `dr1.mer_catalogue_wide_mode` | Deep Fields processed like the Wide Survey | 58 M |
| `dr1.mer_catalogue_deep_survey` | Deep Fields, deep processing | 52 M |
| `dr1.mer_catalogue_deep_mode` | Deep / calibration fields, deep mode | 4.7 M |
| `dr1.mer_catalogue_deep_visits` | Deep Fields, per visit | 253 M |
| `q1.mer_catalogue` | Quick Release Q1 (2025) | 30 M |

ESA does not document the split; the descriptions above come from where the rows lie.
All MER tables share the columns below.

## Useful columns

| Column | Meaning |
|---|---|
| `object_id`, `right_ascension`, `declination` | ID and position (deg, ICRS) |
| `flux_vis_psf`, `fluxerr_vis_psf` | VIS PSF-fit flux, microJy (best for point sources) |
| `flux_vis_3fwhm_aper` | VIS aperture flux, microJy (extended sources) |
| `flux_y_templfit`, `flux_j_templfit`, `flux_h_templfit` | NISP fluxes, microJy |
| `spurious_flag` | 1 = likely spurious detection: require `= 0` |
| `det_quality_flag` | detection-step flags that may indicate corrupted star/galaxy magnitudes (bit mask; bits not defined on the DPDD card). 0 = none set. Near EDF-S only ~17 % of sources with VIS < 20 have 0 (common values: 386, 2, 390) |
| `point_like_prob` | 0 (extended / galaxy) ... 1 (point-like / star); NaN for NIR-only detections |
| `vis_det` | 1 = detected in VIS |
| `segmentation_area` | pixels in the segmentation map (size proxy) |
| `kron_radius`, `ellipticity` | shape |

AB magnitude from flux in microJy: `mag = 23.9 - 2.5 log10(flux)`. So VIS < 20 means
`flux_vis_psf > 10**((23.9-20)/2.5) = 36.3`.

## Traps (ESA TAP service, Nov 2026)

- **NaN values** pass `> 0` and `IS NOT NULL` and sort first with `ORDER BY ... DESC`.
  Always bound: `flux_vis_psf BETWEEN 0 AND 1000000000`.
- **Exponent literals** like `1e9` are rejected ("column name not ADQL compliant"); write
  `1000000000` or `1.0E9`.
- `observation_id` in `dr1.observation_stack` is text: `observation_id = '4280'`.

## Example: the 100 brightest clean VIS sources in an area

```sql
SELECT TOP 100 object_id, right_ascension, declination, flux_vis_psf, point_like_prob
FROM dr1.mer_catalogue_wide_survey
WHERE 1 = CONTAINS(POINT('ICRS', right_ascension, declination),
                   CIRCLE('ICRS', 61.24, -48.42, 1.0))
  AND spurious_flag = 0
  AND flux_vis_psf BETWEEN 0 AND 1000000000
ORDER BY flux_vis_psf DESC
```

Over the whole survey drop the `CONTAINS` (slower). The very brightest sources are bright
(often saturated) stars: say so, or add `point_like_prob BETWEEN 0 AND 0.5` for galaxies.
Add `det_quality_flag = 0` for clean photometry (it removes most of the bright end).

## Example: galaxies with resolvable morphology (Walmsley et al. 2025 cuts)

The selection used for Galaxy Zoo Euclid (arXiv:2503.15310, Sect. 2.1): bright *or*
extended, VIS-detected, unlikely spurious, no Gaia match (not a star). `22.909` microJy
is `I_E = 20.5`. For their extended catalogue, use 700 instead of 1200.

```sql
SELECT object_id, right_ascension, declination, segmentation_area, flux_segmentation,
       mumax_minus_mag, det_quality_flag, point_like_prob
FROM dr1.mer_catalogue_wide_survey
WHERE 1 = CONTAINS(POINT('ICRS', right_ascension, declination),
                   CIRCLE('ICRS', 61.24, -48.42, 0.5))
  AND vis_det = 1 AND spurious_prob < 0.2 AND gaia_id IS NULL
  AND (segmentation_area > 1200
       OR (segmentation_area > 200 AND flux_segmentation BETWEEN 22.909 AND 1000000000))
```

About 4,000 rows per deg² (1200 px) or 7,800 (700 px) near EDF-S. Gaia misses saturated
stars: drop `mumax_minus_mag < -2.6` (the stellar locus) after the query. `gaia_id IS
NULL` means no Gaia match.

**PSF fluxes are wrong for big sources.** `flux_vis_psf` is NaN for ~15 % of sources
larger than 300 px and far too low for extended galaxies (5.8 microJy for a 54,000 px
galaxy whose `flux_segmentation` is 3,350). Use `flux_segmentation` for galaxy
brightness.
