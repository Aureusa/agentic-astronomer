# Skills

Procedures and judgement for agents using the agentic-astronomer tools. Each skill lives in
`skills/<name>/SKILL.md` (frontmatter `name` and a `description` saying *when* to use it),
with reference files and scripts next to it. Scripts call the `agentic_astronomer` library.

| Skill | Use it for |
|---|---|
| [cutout-dataset](cutout-dataset/SKILL.md) | many cutouts: from a file, a catalogue selection, ML training sets (sky-region splits), empty / blank-sky cutouts |
| [inspect-cutouts](inspect-cutouts/SKILL.md) | checking a set of cutouts and writing `flags.csv` (mechanical checks + looking at mosaics); study references for pretraining sets and blank backgrounds |
| [multiwavelength-lookup](multiwavelength-lookup/SKILL.md) | one target across archives: coverage, images from every archive, catalogues |
| [psf-models](psf-models/SKILL.md) | PSFs: survey models (Euclid), HST/JWST libraries, empirical PSFs from stars; single and batch retrieval |

Each skill was written to fix a failure seen in the eval runs (`evals/`), and is kept only
if it measurably helps there.
