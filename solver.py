#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from PIL import Image


CARD_MIN_WORDS = 12
EPS = 1e-9


@dataclass
class Species:
    name: str
    kind: str
    calories_needed: int
    calories_provided: int
    depth_range: str
    temperature_range: str
    food_sources: list[str] = field(default_factory=list)
    eaten_by: list[str] = field(default_factory=list)


@dataclass
class StepLog:
    eater: str
    calories_needed: int
    unmet_need: float
    consumed: list[tuple[str, float]]


@dataclass
class Solution:
    habitat: tuple[str, str]
    producers: list[str]
    animals: list[str]
    valid: bool
    total_unmet: float
    failures: list[tuple[str, float]]
    steps: list[StepLog]


def normalize_name(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).replace(" ,", ",")


def parse_int(text: str) -> int | None:
    m = re.search(r"(\d{2,6})", text.replace(",", ""))
    return int(m.group(1)) if m else None


def run_tesseract_tsv(image_path: Path) -> list[dict[str, str]]:
    cmd = ["/opt/homebrew/bin/tesseract", str(image_path), "stdout", "--psm", "6", "tsv"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    rows = list(csv.DictReader(result.stdout.splitlines(), delimiter="\t"))
    return [row for row in rows if row.get("text", "").strip()]


def words_to_lines(tsv_rows: list[dict[str, str]]) -> list[dict]:
    grouped: dict[tuple[int, int, int, int], list[dict[str, str]]] = {}
    for row in tsv_rows:
        key = (
            int(row["block_num"]),
            int(row["par_num"]),
            int(row["line_num"]),
            int(row["page_num"]),
        )
        grouped.setdefault(key, []).append(row)

    lines = []
    for words in grouped.values():
        words = sorted(words, key=lambda r: int(r["left"]))
        text = " ".join(w["text"].strip() for w in words).strip()
        left = min(int(w["left"]) for w in words)
        top = min(int(w["top"]) for w in words)
        right = max(int(w["left"]) + int(w["width"]) for w in words)
        bottom = max(int(w["top"]) + int(w["height"]) for w in words)
        lines.append(
            {
                "text": text,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "width": right - left,
                "height": bottom - top,
            }
        )
    return sorted(lines, key=lambda r: (r["top"], r["left"]))


def cluster_columns(lines: list[dict], x_gap: int = 120) -> list[list[dict]]:
    if not lines:
        return []
    centers = sorted((line["left"] + line["right"]) / 2 for line in lines)
    buckets: list[list[float]] = []
    for center in centers:
        if not buckets or abs(center - sum(buckets[-1]) / len(buckets[-1])) > x_gap:
            buckets.append([center])
        else:
            buckets[-1].append(center)
    col_centers = [sum(bucket) / len(bucket) for bucket in buckets]
    columns = [[] for _ in col_centers]
    for line in lines:
        center = (line["left"] + line["right"]) / 2
        idx = min(range(len(col_centers)), key=lambda i: abs(col_centers[i] - center))
        columns[idx].append(line)
    return [sorted(col, key=lambda r: r["top"]) for col in columns]


def split_cards_in_column(lines: list[dict], y_gap: int = 40) -> list[list[dict]]:
    if not lines:
        return []
    cards = [[lines[0]]]
    for line in lines[1:]:
        prev = cards[-1][-1]
        if line["top"] - prev["bottom"] > y_gap:
            cards.append([line])
        else:
            cards[-1].append(line)
    return cards


def extract_cards_from_image(image_path: Path) -> list[list[str]]:
    rows = run_tesseract_tsv(image_path)
    lines = words_to_lines(rows)
    relevant = [
        line
        for line in lines
        if not re.search(r"Ecosystem game|Simulation|YOU IN CONSULTING|Solution attempt|FREE", line["text"], re.I)
    ]
    cards = []
    for column in cluster_columns(relevant):
        for card in split_cards_in_column(column):
            texts = [line["text"] for line in card if line["text"].strip()]
            if len(texts) >= 4 and sum(len(t.split()) for t in texts) >= CARD_MIN_WORDS:
                cards.append(texts)
    return cards


def parse_food_list(text_lines: list[str], anchor: str) -> list[str]:
    joined = "\n".join(text_lines)
    match = re.search(anchor + r"\s*(.+?)(?:$|\n[A-Z][A-Z ]+:|\n[A-Z][a-z]+ )", joined, re.I | re.S)
    if not match:
        return []
    chunk = match.group(1).replace("\n", " ")
    items = [normalize_name(x) for x in re.split(r",|;", chunk) if normalize_name(x)]
    cleaned = []
    for item in items:
        if item.lower() in {"sunlight", "waste", "none"}:
            continue
        cleaned.append(item)
    return cleaned


def infer_kind(lines: list[str]) -> str:
    if any(re.search(r"CALORIES NEEDED\s*0\b", line, re.I) for line in lines):
        return "Producer"
    return "Animal"


def parse_species_card(lines: list[str]) -> Species | None:
    if not lines:
        return None
    name = normalize_name(lines[0])
    kind = infer_kind(lines)
    joined = "\n".join(lines)

    needed_match = re.search(r"CALORIES NEEDED\s*(\d+)", joined, re.I)
    provided_match = re.search(r"CALORIES PROVIDED\s*(\d+)", joined, re.I)
    depth_match = re.search(r"DEPTH RANGE\s*([0-9]{1,2}\s*-\s*[0-9]{1,2}\s*m)", joined, re.I)
    temp_match = re.search(r"TEMPERATURE RANGE\s*([0-9]{1,2}\.?[0-9]?\s*-\s*[0-9]{1,2}\.?[0-9]?\s*[°º]?\s*C)", joined, re.I)

    if not provided_match or not depth_match or not temp_match:
        return None

    food_sources = parse_food_list(lines, r"FOOD SOURCES[: ]*")
    eaten_by = parse_food_list(lines, r"EATEN BY[: ]*")

    return Species(
        name=name,
        kind=kind,
        calories_needed=int(needed_match.group(1)) if needed_match else 0,
        calories_provided=int(provided_match.group(1)),
        depth_range=normalize_name(depth_match.group(1)).replace(" m", "").replace("m", ""),
        temperature_range=normalize_name(temp_match.group(1)).replace(" °C", "").replace(" ºC", "").replace(" C", ""),
        food_sources=food_sources,
        eaten_by=eaten_by,
    )


def parse_images(image_paths: list[Path]) -> list[Species]:
    species = []
    seen = set()
    for image_path in image_paths:
        for card in extract_cards_from_image(image_path):
            parsed = parse_species_card(card)
            if not parsed:
                continue
            if parsed.name in seen:
                continue
            species.append(parsed)
            seen.add(parsed.name)
    return species


def build_species_map(species_list: Iterable[Species]) -> dict[str, Species]:
    species_map = {s.name: s for s in species_list}
    # Backfill food sources from producer cards' "eaten by" if OCR missed animal card sources.
    for s in list(species_map.values()):
        if s.kind == "Producer":
            for eater in s.eaten_by:
                if eater in species_map and s.name not in species_map[eater].food_sources:
                    species_map[eater].food_sources.append(s.name)
    return species_map


def group_by_habitat(species_map: dict[str, Species]) -> dict[tuple[str, str], dict[str, list[str]]]:
    buckets: dict[tuple[str, str], dict[str, list[str]]] = {}
    for s in species_map.values():
        key = (s.depth_range, s.temperature_range)
        buckets.setdefault(key, {"producers": [], "animals": []})
        buckets[key]["producers" if s.kind == "Producer" else "animals"].append(s.name)
    return buckets


def simulate_solution(species_map: dict[str, Species], subset_order: list[str]) -> tuple[bool, float, list[tuple[str, float]], list[StepLog]]:
    subset = set(subset_order)
    remaining = {name: species_map[name].calories_provided for name in subset}
    eaten = {name: False for name in subset}
    steps: list[StepLog] = []

    while True:
        candidates = [name for name in subset_order if not eaten[name]]
        if not candidates:
            break
        max_provided = max(remaining[name] for name in candidates)
        eater = next(name for name in subset_order if name in candidates and remaining[name] == max_provided)
        need_left = float(species_map[eater].calories_needed)
        consumed: list[tuple[str, float]] = []

        while need_left > EPS:
            edible = [src for src in species_map[eater].food_sources if src in subset and remaining[src] > EPS]
            if not edible:
                break
            top_amount = max(remaining[src] for src in edible)
            top_sources = [src for src in edible if abs(remaining[src] - top_amount) <= EPS]
            share = need_left / len(top_sources)
            moved = 0.0
            for src in top_sources:
                amount = min(remaining[src], share)
                remaining[src] -= amount
                moved += amount
                if amount > EPS:
                    consumed.append((src, round(amount, 2)))
            if moved <= EPS:
                break
            need_left -= moved

        eaten[eater] = True
        steps.append(
            StepLog(
                eater=eater,
                calories_needed=species_map[eater].calories_needed,
                unmet_need=round(need_left, 2),
                consumed=consumed,
            )
        )

    failures = [
        (step.eater, step.unmet_need)
        for step in steps
        if species_map[step.eater].kind == "Animal" and step.unmet_need > EPS
    ]
    return len(failures) == 0, round(sum(v for _, v in failures), 2), failures, steps


def search_best_solution(species_map: dict[str, Species]) -> Solution | None:
    best: Solution | None = None
    habitats = group_by_habitat(species_map)
    for habitat, grouped in habitats.items():
        producers = grouped["producers"]
        animals = grouped["animals"]
        if len(producers) < 3 or len(animals) < 5:
            continue
        for animal_combo in itertools.combinations(sorted(animals), 5):
            subset_order = list(sorted(producers)) + list(animal_combo)
            valid, total_unmet, failures, steps = simulate_solution(species_map, subset_order)
            solution = Solution(
                habitat=habitat,
                producers=list(sorted(producers)),
                animals=list(animal_combo),
                valid=valid,
                total_unmet=total_unmet,
                failures=failures,
                steps=steps,
            )
            if best is None:
                best = solution
                continue
            score = (0 if solution.valid else 1, solution.total_unmet)
            best_score = (0 if best.valid else 1, best.total_unmet)
            if score < best_score:
                best = solution
            if solution.valid:
                return solution
    return best


def format_tree(solution: Solution) -> str:
    lines = []
    lines.append(f"Habitat: depth {solution.habitat[0]} m, temperature {solution.habitat[1]} C")
    lines.append("Selected producers: " + ", ".join(solution.producers))
    lines.append("Selected animals: " + ", ".join(solution.animals))
    lines.append(f"Verdict: {'VALID' if solution.valid else 'NOT VALID'}")
    if solution.failures:
        lines.append(
            "Failures: " + ", ".join(f"{name} ({unmet:.2f} unmet)" for name, unmet in solution.failures)
        )
    lines.append("")
    lines.append("Food tree:")
    for idx, step in enumerate(solution.steps, start=1):
        if step.calories_needed == 0:
            lines.append(f"{idx}. {step.eater}: producer, no consumption")
        else:
            parts = ", ".join(f"{src} ({amt:.2f})" for src, amt in step.consumed) if step.consumed else "nothing"
            status = "met" if step.unmet_need <= EPS else f"failed with {step.unmet_need:.2f} unmet"
            lines.append(f"{idx}. {step.eater}: ate {parts} -> {status}")
    return "\n".join(lines)


def write_outputs(species_map: dict[str, Species], solution: Solution | None, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "parsed_species.json").open("w") as f:
        json.dump([asdict(s) for s in species_map.values()], f, indent=2)
    if solution:
        with (output_dir / "best_solution.json").open("w") as f:
            json.dump(asdict(solution), f, indent=2)
        with (output_dir / "food_tree.txt").open("w") as f:
            f.write(format_tree(solution) + "\n")


def load_species_from_json(path: Path) -> list[Species]:
    data = json.loads(path.read_text())
    return [Species(**item) for item in data]


def main() -> int:
    parser = argparse.ArgumentParser(description="Solve the McKinsey ecosystem screenshot puzzle from images.")
    parser.add_argument("inputs", nargs="+", help="Input image paths or a parsed_species.json file")
    parser.add_argument("--output-dir", default="solver_output", help="Directory for parsed data and solution output")
    args = parser.parse_args()

    paths = [Path(x).expanduser().resolve() for x in args.inputs]
    output_dir = Path(args.output_dir).expanduser().resolve()

    if len(paths) == 1 and paths[0].suffix.lower() == ".json":
        species_list = load_species_from_json(paths[0])
    else:
        species_list = parse_images(paths)

    if not species_list:
        print("No species could be parsed from the provided inputs.", file=sys.stderr)
        return 1

    species_map = build_species_map(species_list)
    solution = search_best_solution(species_map)
    write_outputs(species_map, solution, output_dir)

    print(f"Parsed {len(species_map)} species.")
    if solution is None:
        print("No habitat bucket had enough species to search.")
        return 1
    print(format_tree(solution))
    if not solution.valid:
        print("\nClosest attempt written to output files.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
