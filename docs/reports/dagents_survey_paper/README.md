# Dagents: the proposal paper

This folder holds the LaTeX source of *Dagents: Governing Analytics and Learning
across Data Sources That Cannot Be Pooled*. The built paper is
[`../dagents_survey_paper.pdf`](../dagents_survey_paper.pdf). The slide deck in
[`docs/presentation/survey/`](../../presentation/survey/) follows the same order,
with the survey's detail in a backup section.

The paper starts from GRAILS (Kulkarni and Ramanathan, AIES 2025). `design.tex`
states the Dagents model and its ten principles without reference to a language or
product. `architecture.tex` describes the implementation and compares it with the
model, principle by principle (Table 2). The paper then tests the design on the
stroke demo, then compares it with 294 papers, products and regulations and
states its limits.

## Files

| File | Contents |
|---|---|
| `dagents_survey_paper.tex` | The main file: preamble, title and the order of the sections |
| `sections/` | One file per section; `survey.tex` is the related work, and `appendix_method.tex` says how the survey was done |
| `dagents_survey_paper.bib` | 381 references, in BibTeX; the paper cites 298 of them with numbers, and the slide deck builds its reference slides from the same file |
| `core.bib` | The references only the case study and the design section need |
| `merge_bib.py` | Merges bibliographies, keeping one entry per key and per DOI |
| `survey-notes/` | The research notes behind each group of related work, longer than the paper's survey section: a synthesis, one entry per work with the seven dimensions, quotes with page or section numbers, and an "Unverified" list. `BRIEF.md` is the brief every family followed |

## Build

TeX Live with `latexmk` is enough:

```bash
cd docs/reports/dagents_survey_paper
latexmk -pdf -outdir=build dagents_survey_paper.tex
cp build/dagents_survey_paper.pdf ../dagents_survey_paper.pdf
```

`build/` is ignored by git. The PDF in `docs/reports/` is listed on the site's
Resources page, so after copying it run
`.venv/bin/python scripts/export_presentations.py --write` and commit
`docs/presentation/resources.json` with it.

## How the references were checked

The survey was written in November 2026. Every academic reference was checked
against Crossref or the arXiv API: authors, title, venue, year and DOI or arXiv
id. Products and standards are cited by their official pages, with the date they
were read. Where a page could only be read through search results, the notes in
`survey-notes/` say so, and claims that could not be checked are listed in each
note's "Unverified" section and kept out of the paper.

## Numbers from the repository

The case study's numbers come from the healthcare demo, run with the planner
built from `bindings/ocaml`:

- `apps/healthcare-demo/scripts/run_pilot.sh` prints the release gates and the
  decision.
- The cost of the Guard compares a pilot run with the committed classification
  with one where `hours_since_onset` and `systolic_bp` are lowered to medium
  sensitivity: 0.7864 against 0.7859 size-weighted AUC.
- The per-hospital scores of the same candidate on exact and guarded records
  come from the records the LMA gave its Guard in the validation round, as in
  `apps/healthcare-demo/tests/test_federated_pilot.py`.

## Status

This is a draft. It uses the authors' two-column template: the `article` class
at 10 pt in two columns, with IEEE-style author macros defined in the preamble.
The margins are set with `geometry` close to an IEEE conference page (0.65 in
at the sides, 0.75 in at the top, 1 in at the bottom), because the article
class leaves about 1.4 in at each side in two-column mode. Wide tables, wide
figures and the code listing span both columns, and the one-table appendix is
set in one column. The venue is
still to be decided; a venue's own class file would replace the template's
first lines.
