"""Build the two blinded handoffs from a completed four-arm Sol pilot."""
import argparse
from itertools import combinations
import json
from pathlib import Path
from random import Random
from zipfile import ZIP_DEFLATED, ZipFile

from hyparena import METHOD_V4_VERSION
from scripts.argon import generation_tasks
from scripts.docs.build_evaluator_kit import build_kit
from scripts.evolution.generate_sol_pilot import ARMS, PILOTS

JUDGE_README = """# Независимый слепой судья v4.1

Проводите каждый проход в отдельной новой сессии судьи.
Используйте один файл пар на проход. Во втором проходе передайте
`judge_pairs_reversed.json` под именем `judge_pairs.json`.
Сохраните ответы как `forward.json` и `reversed.json`.
В оба прохода передайте те же гипотезы и `dossier.json` из оценки по мануалу.

Организатор сводит оба ответа командой:

```sh
python judge_components.py --judge forward.json --pairs judge_pairs.json \\
  --judge-reversed reversed.json --pairs-reversed judge_pairs_reversed.json \\
  --results results.json --out judge_summary.json
```

Для одного прохода достаточно `--judge` и `--pairs`. Сводка сохраняет результаты
каждого прохода. Разногласие при определённых ответах даёт ничью по компоненту.
Если один из ответов `undetermined`, компонент в сводке остаётся неопределённым.
"""


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def build(directory, output, arms=ARMS):
    generation_tasks.DIR = directory
    rows = []
    tasks = {}
    for arm in arms:
        tasks[arm] = json.loads((directory / f"task_{arm}.json").read_text())
        answer = json.loads((directory / f"answer_{arm}.json").read_text())
        problems = generation_tasks.format_problems(arm, answer)
        if problems:
            raise ValueError(f"{arm}: {'; '.join(problems)}")
        for h in answer["hypotheses"]:
            rows.append((arm, h))

    cutoffs = {task["T"] for task in tasks.values()}
    if len(cutoffs) != 1 or any(task["n"] != 5 for task in tasks.values()) or len(rows) != 20:
        raise ValueError("expected four arms of five hypotheses with a single cutoff")
    if len({h["id"] for _, h in rows}) != len(rows) or len({h["claim"].strip() for _, h in rows}) != len(rows):
        raise ValueError("duplicate source ID or exact claim")
    cutoff = cutoffs.pop()
    random = Random(20261130)
    random.shuffle(rows)
    ids = [f"H{i:02}" for i in range(1, len(rows) + 1)]
    blind = {"topic": tasks[arms[0]]["topic"], "as_of": cutoff, "hypotheses": [
        {"id": hid, **{field: h[field] for field in ("claim", "rationale", "experiment")}}
        for hid, (_, h) in zip(ids, rows, strict=True)
    ]}
    key = {"as_of": cutoff, "assignments": [
        {"hypothesis_id": hid, "condition": arm.upper(), "original_id": h["id"]}
        for hid, (arm, h) in zip(ids, rows, strict=True)
    ]}
    random.shuffle(ids)
    half = len(ids) // 2
    pair_ids = [
        [ids[j], ids[i]] if j - i > half or (j - i == half and i % 2) else [ids[i], ids[j]]
        for i, j in combinations(range(len(ids)), 2)
    ]
    random.shuffle(pair_ids)

    def pair_list(reverse=False):
        return {"pairs": [
            {"pair_id": f"P{i:03}", "hypothesis_ids": pair[::-1] if reverse else pair}
            for i, pair in enumerate(pair_ids, 1)
        ]}

    output.mkdir(parents=True, exist_ok=True)
    (directory / "judge_blind_key.json").write_text(dump(key), encoding="utf-8")
    manual = output / f"hyp-arena-{METHOD_V4_VERSION}-evaluation-Sol-20.zip"
    judge = output / "hyp-arena-judge-v4.1-Sol-190.zip"
    build_kit(manual, cutoff)
    with ZipFile(manual, "a", ZIP_DEFLATED) as z:
        z.writestr("judge_hypotheses_blind.json", dump(blind))
    root = Path(__file__).resolve().parents[2]
    with ZipFile(judge, "w", ZIP_DEFLATED) as z:
        z.writestr("README.md", JUDGE_README)
        z.writestr("judge_hypotheses_blind.json", dump(blind))
        z.writestr("judge_pairs.json", dump(pair_list()))
        z.writestr("judge_pairs_reversed.json", dump(pair_list(reverse=True)))
        z.write(root / "docs/method/judge-instructions-v4.1.md", "judge-instructions-v4.1.md")
        z.write(root / "scripts/calibration/judge_components.py", "judge_components.py")
    print(manual)
    print(judge)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pilot", choices=PILOTS, default="v5-v6")
    args = parser.parse_args()
    build(args.directory, args.out, PILOTS[args.pilot])
