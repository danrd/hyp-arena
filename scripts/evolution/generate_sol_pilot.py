"""Run the four-arm Sol prompt pilot, retaining requests, responses and billing. Use --dry-run to validate inputs."""
import argparse
import json
import os
from pathlib import Path
from decimal import Decimal
import sys
import time

import httpx
from scripts.evolution import generation_tasks
from scripts.evolution.generate_api import allows_literature_search, billing, prompt, URL

MODEL = "gpt-6.2-sol"
CAP = Decimal("3.01")
RESERVE = Decimal("0.55")
ARMS = ("a5", "bs5", "a6", "bs6")
PILOTS = {
    "v5-v6": ARMS,
    "v6-v7": ("a6", "bs6", "a7", "bs7"),
    "v5-v7": ("a5", "bs5", "a7", "bs7"),
    "v5-v8": ("a5", "bs5", "a8", "bs8"),
    "v7-v8": ("a7", "bs7", "a8", "bs8"),
    "v5-v9": ("a5", "bs5", "a9", "bs9"),
    "v8-v9": ("a8", "bs8", "a9", "bs9"),
}


def request_body(task, *, web_search=None):
    body = {"model": MODEL, "input": prompt(task), "max_output_tokens": 20000,
            "reasoning": {"effort": "medium"}, "stream": True}
    use_search = allows_literature_search(task) if web_search is None else bool(web_search)
    if use_search:
        body.update(tools=[{"type": "web_search"}], max_tool_calls=10)
    return body


def save(root, name, data):
    dest = root / f'{name}.json'
    tmp = dest.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    tmp.replace(dest)

def counter():
    value = billing()
    return Decimal(str(value)) if value is not None else None

def run_request(body, path, headers):
    started = time.monotonic()
    terminal = {}
    with path.open('x') as journal:
        with httpx.stream('POST', URL, headers=headers, json=body, timeout=httpx.Timeout(45, read=600)) as response:
            if response.status_code != 200:
                response.read()
                return response.status_code, {'error': response.text[:3000]}
            for line in response.iter_lines():
                if line.startswith('data:'):
                    data = line[5:].strip()
                    if not data or data == '[DONE]':
                        continue
                    event = json.loads(data)
                    journal.write(data + '\n')
                    journal.flush()
                    if event.get('type') == 'error':
                        terminal = {'status': 'error', 'error': event.get('error')}
                    if event.get('type') in ('response.completed', 'response.incomplete', 'response.failed'):
                        terminal = event.get('response') or {}
                        print('Provider terminal event in', round(time.monotonic() - started), 's', flush=True)
            return response.status_code, terminal

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pilot", choices=PILOTS, default="v5-v6")
    parser.add_argument("--web-search", action="store_true", help="Enable web_search across all arms without injecting biomedical PMID lines into v6–v9 prompts")
    args = parser.parse_args()
    root = args.directory
    arms = PILOTS[args.pilot]
    tasks = {arm: json.loads((root / f"task_{arm}.json").read_text()) for arm in arms}
    if any(task["task"] != f"generation_{arm.upper()}" for arm, task in tasks.items()):
        parser.error("task IDs must match their arm")
    if len({(task["T"], task["n"]) for task in tasks.values()}) != 1:
        parser.error("all tasks must use the same cutoff and pool size")
    if args.pilot == "v6-v7" and len({task["instructions"][0] for task in tasks.values()}) != 1:
        parser.error("the v6/v7 comparison requires the same opening task paragraph")
    if args.dry_run:
        print(json.dumps({arm: {"model": MODEL, "search": (True if args.web_search else allows_literature_search(task)), "n": task["n"],
                                "cutoff": task["T"]} for arm, task in tasks.items()}, indent=2))
        return
    if os.environ.get("ALLOW_PAID") != "1":
        parser.error("paid call: set ALLOW_PAID=1")
    key = os.environ.get("COMET_API_KEY") or os.environ.get("COMETAPI_KEY")
    if not key:
        parser.error("Comet API key is missing")
    headers = {"Authorization": f"Bearer {key}"}
    generation_tasks.DIR = root
    log_path = root / 'generation_log.json'
    if log_path.exists():
        log = json.loads(log_path.read_text())
        initial = Decimal(log['meter_start'])
    else:
        initial = counter()
        if initial is None:
            sys.exit('Billing counter unavailable before paid calls.')
        log = {'model': MODEL, 'meter_start': str(initial), 'budget_usd': str(CAP), 'arms': {}}
        save(root, 'generation_log', log)
    for arm in arms:
        if (root / f'answer_{arm}.json').exists():
            continue
        if (root / f'events_{arm}.jsonl').exists():
            sys.exit(f'{arm} has a previous request without a complete answer. Inspect events before retrying.')
        latest = max((p.stat().st_mtime for p in root.rglob('events_*.jsonl')), default=0)
        remaining_cooldown = 80 - (time.time() - latest)
        if remaining_cooldown > 0:
            deadline = time.monotonic() + remaining_cooldown
            while time.monotonic() < deadline:
                time.sleep(min(20, max(0, deadline - time.monotonic())))
        before = counter()
        if before is None or (before - initial) / 100 + RESERVE > CAP:
            sys.exit(f'Billing unavailable or budget reserve reached before {arm}.')
        body = request_body(tasks[arm], web_search=(True if args.web_search else None))
        save(root, f'request_{arm}', body)
        print(f'{arm} started', flush=True)
        try:
            http_status, result = run_request(body, root / f'events_{arm}.jsonl', headers)
        except httpx.HTTPError as exc:
            http_status, result = None, {'error': type(exc).__name__}
        save(root, f'raw_{arm}', result)
        text = ''.join(c.get('text', '') for item in result.get('output', []) if item.get('type') == 'message'
                       for c in item.get('content', []) if c.get('type') == 'output_text').strip()
        if text.startswith('```') and text.endswith('```'):
            text = text.split('\n', 1)[1][:-3].strip()
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        rows = answer.get('hypotheses', []) if isinstance(answer, dict) else []
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) and isinstance(answer, dict):
            issues = generation_tasks.format_problems(arm, answer)
        else:
            issues = ["invalid JSON reply or hypothesis list"]
        if arm.endswith("5") and isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            for row in rows:
                if sum(len(str(row.get(k) or "")) for k in ("claim", "rationale", "experiment")) > 4000:
                    issues.append(f"{row.get('id')}: text exceeds 4000 characters")
                if arm == "bs5" and any(not isinstance(row.get(k), dict) or not row[k] for k in ("card", "check")):
                    issues.append(f"{row.get('id')}: missing v5 card or check")
        returned = result.get("model")
        if returned and not (returned == MODEL or returned.startswith(MODEL + "-")):
            issues.append("provider reported a different model")
        valid = not issues
        end = counter()
        meta = {'http_status': http_status, 'status': result.get('status'), 'model': returned, 'usage': result.get('usage'),
                'incomplete_details': result.get('incomplete_details'), 'row_count': len(rows) if isinstance(rows, list) else 0, 'verified_structure': valid, 'format_problems': issues,
                'meter_before': str(before), 'meter_after': str(end) if end is not None else None}
        log['arms'][arm] = meta
        if end is not None:
            log['meter_total_delta_usd'] = str((end - initial) / 100)
        save(root, 'generation_log', log)
        print(arm, http_status, result.get('status'), meta['row_count'], 'valid', valid, 'amount', log.get('meter_total_delta_usd'), flush=True)
        if http_status != 200 or result.get('status') != 'completed' or not valid:
            sys.exit(f'{arm} requires inspection before any additional requests.')
        save(root, f'answer_{arm}', answer)


if __name__ == "__main__":
    main()
