# Ecosystem OCR Solver

This tool takes screenshots of the ecosystem game, extracts species data with OCR, groups species by exact habitat, and searches for a valid solution using the game rules:

- exactly 8 species total
- exactly 3 producers and 5 animals
- all 8 must share the same depth range and temperature range
- animals eat once in descending order of current calories provided
- each animal chooses the highest-current-calorie allowed source
- ties split equally
- if a source is exhausted, the animal continues to the next best allowed source

## Requirements

- Python 3
- `tesseract` installed at `/opt/homebrew/bin/tesseract`
- `Pillow`

## Usage

Run on screenshots:

```bash
python3 solver.py /path/to/image1.png /path/to/image2.png /path/to/image3.png --output-dir ./out
```

Run on a pre-parsed JSON file:

```bash
python3 solver.py ./out/parsed_species.json --output-dir ./out2
```

## Output

The tool writes:

- `parsed_species.json`
- `best_solution.json`
- `food_tree.txt`

## Notes

The rule engine is exact. OCR is the only imperfect step, so for best results:

- use screenshots that show full cards clearly
- avoid heavy video overlays or cropped-off text
- include all producer and animal pages

If OCR misses a field, edit `parsed_species.json` and rerun the solver on that JSON file.
