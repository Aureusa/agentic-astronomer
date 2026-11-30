# Image artefacts that are in the data, not in our tools

When a cutout looks wrong, check this list before assuming a bug. Every cutout is one
request and one file; nothing is stitched together by agentic-astronomer.

## Euclid observation stacks (no MER mosaic)

- **What you see:** a blocky patchwork of rectangles with different sky levels, darkest
  where a large galaxy is.
- **Why:** where no MER mosaic exists (e.g. the core of M81 in DR1), the cutout comes from
  a single-observation stack. Each VIS detector quadrant had its own sky level subtracted;
  on a large galaxy that estimate includes galaxy light, so those quadrants are
  over-subtracted. The result notes say "observation stack"; mosaics label it
  "(obs. stack, no MER)". `target-cutouts` skips stacks unless `allow_stacks=True`.
- **Use for:** a look at the object; not for photometry of extended emission.

## Pan-STARRS (and other ground-based surveys) around large galaxies

- **What you see:** dark lanes or blotches around a bright extended galaxy, sometimes with
  edges along survey cell boundaries.
- **Why:** the survey's sky subtraction treats the galaxy's outskirts as sky and
  over-subtracts. DSS2, 2MASS, WISE and GALEX usually show large galaxies more faithfully.

## HST (HAPcut)

- **What you see:** data only inside a rotated square or an irregular shape; black elsewhere.
- **Why:** HST's field of view is small (ACS/WFC about 3.4 arcmin) and the cutout includes
  areas HST never observed. Ask for a smaller size or another filter
  (the result notes list the filters available there).

## TESS (TESScut)

- **What you see:** a few very large pixels (21 arcsec each) and a time series, not a
  sharp image. The quick-look shows the median over time.

## Saturated stars in Euclid mosaics

- **What you see:** a bright star with diffraction spikes and a black core.
- **Why:** saturated pixels are set to exactly 0 in the MER mosaics (not NaN), so the core
  is darker than the surrounding wings. Flag these for most uses.
