---
name: psf-models
description: Use when the user needs a PSF (point-spread function) of a telescope, survey or band - e.g. for their mock images or simulations, PSF matching, or comparing PSFs across a field or across surveys. Covers which source of PSF to use per survey, single and batch retrieval, and checks. Retrieval only: convolving or building mocks is the user's own work.
---

# PSF models

A PSF from these tools is a FITS image: odd size, normalised to sum 1, peak in the central
pixel, on the survey's pixel grid (header `PIXSCALE`, arcsec/px). Its header and
provenance say what it is (`PSFKIND`): the survey's own **model**, a published **library**,
or **empirical** (built here from isolated Gaia stars in an image of the field).

## 1. Pick the source

| Survey / band | Call | Kind |
|---|---|---|
| Euclid DR1 / Q1: `VIS`, `NIR_Y`, `NIR_J`, `NIR_H`, external `DES_G/R/I/Z` | `get_psf(archive="euclid-dr1", band="VIS")` | survey model (MER PSF grid of the tile: the PSF of our Euclid cutouts; DES bands only have 21 px catalogue stamps, wings cut) |
| HST: ACS/WFC, ACS/HRC, ACS/SBC, WFC3/UVIS, WFC3/IR, WFPC2 | `get_psf(archive="mast", band="HST:F814W")` or `"HST:WFC3IR:F160W"` | library (STScI empirical PSFs) |
| JWST: NIRCam (per detector), NIRISS, MIRI | `get_psf(archive="mast", band="JWST:F200W")`, `"JWST:NRCB3:F200W"`, `"JWST:MIRI:F770W"` | library |
| Pan-STARRS g r i z y | `get_psf(archive="panstarrs", band="r")` | empirical |
| Legacy Surveys DR10 g r i z | `get_psf(archive="legacysurvey", band="z")` | empirical |
| 2MASS, WISE, GALEX, other HiPS | `get_psf(archive="hips2fits", band="2MASS-K")` | empirical, if the HiPS is linear (AllWISE Atlas images are PSF-convolved: W1 FWHM ~8-9", not 6") |

`method="auto"` (default) uses the model/library where one exists, else empirical.
`method="empirical"` also works for Euclid: a good cross-check of the model (they should
agree within ~10 % in FWHM).

- **Empirical PSFs are refused on non-linear images.** HiPS tiles of Pan-STARRS are
  display-scaled and DSS is photographic: the tool checks star flux against Gaia G and
  says so. Use `panstarrs` / `legacysurvey` (calibrated images) instead.
- **Library PSFs (HST/JWST) are for a detector position, not a sky position** (default:
  the detector centre); they vary across the detector and with time. Say so.
- **Euclid stamps are 12" apart**; the nearest one is used (the notes give the offset).
  Max size 119 px (11.9").

## 2. One or many

- One PSF: `get_psf(archive, target, band, size_px=None)`. Empirical ones take ~20-60 s.
- Many (positions x surveys): `start_psf_batch(surveys=["euclid-dr1:VIS",
  "euclid-dr1:NIR_H", "mast:JWST:F200W"], sources=<file> | target=<one>)`, then
  `job_status`. Output folder: one FITS per PSF, `manifest.csv` (kind, FWHM, status),
  `cube_<archive>_<band>.fits` (one plane per position + a POSITIONS table) and
  `mosaic.png`. Use it for PSF variation over a field, one PSF per simulated object, or a
  set of bands for matched mocks.

## 3. Check before using

Report for every PSF: kind, source, pixel scale, FWHM, size. Sanity-check the FWHM against
the survey (Euclid VIS ~0.17-0.2", NISP ~0.45-0.55" on the 0.1" MER grid; HST optical
~0.07-0.1"; JWST F200W ~0.07"; ground-based ~0.8-1.5"). Show the PSF with
`quicklook(stretch="log")`. For empirical PSFs also report `n_stars` (fewer than ~15 means
noisy wings: say so, or use a larger field).

## Pitfalls

- Convolve with a PSF on the *same pixel scale* as the image; never mix a 0.1" PSF with
  a 0.3" image.
- Do not renormalise a cropped PSF yourself; ask for a larger `size_px` if wings matter.
- PSF matching between bands (e.g. VIS to NISP): the kernel comes from the two PSFs
  (photutils `create_matching_kernel`); both must be on the same grid first.
