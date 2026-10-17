"""Run eval scenarios.

    uv run python -m chatty.evals                  offline: fake speaker, no judge, free
    uv run python -m chatty.evals --live           the configured models; spends tokens
    uv run python -m chatty.evals -k returns       only scenarios whose name contains "returns"

Offline runs check the deterministic parts (prompts, hints, database state). Judge checks
need --live. Exit status is 1 when any check fails.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from chatty.config import Settings
from chatty.evals.runner import CheckResult, ScenarioResult, run_scenario
from chatty.evals.scenario import load_dir
from chatty.models import build_provider
from chatty.providers.fake import FakeProvider

DEFAULT_DIR = Path(__file__).resolve().parents[3] / "evals" / "scenarios"


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m chatty.evals")
    parser.add_argument("--live", action="store_true", help="use the configured models")
    parser.add_argument("-k", dest="match", help="only scenarios whose name contains this")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--out", type=Path, help="write a JSON report here")
    parser.add_argument("-v", "--verbose", action="store_true", help="print transcripts")
    parser.add_argument(
        "--embeddings", help="override CHATTY_EMBEDDINGS (auto, off, hash or a model name)"
    )
    args = parser.parse_args(argv)

    scenarios = [s for s in load_dir(args.dir) if not args.match or args.match in s.name]
    if not scenarios:
        print(f"no scenarios found in {args.dir}", file=sys.stderr)
        return 2

    base = Settings()
    if args.embeddings:
        base = base.model_copy(update={"embeddings": args.embeddings})
    if args.live:
        if base.provider == "fake":
            print("--live needs CHATTY_PROVIDER set to a real provider", file=sys.stderr)
            return 2
        speaker = build_provider(base, "speaker")
        memory = build_provider(base, "memory")
        judge = build_provider(base, "judge")
        print(f"live: speaker {speaker.model}, memory {memory.model}, judge {judge.model}\n")
    else:
        base = base.model_copy(update={"provider": "fake"})
        speaker = FakeProvider(chunk_delay=0)
        memory = speaker
        judge = None

    results: list[ScenarioResult] = []
    try:
        for scenario in scenarios:
            try:
                result = await run_scenario(
                    scenario, speaker=speaker, judge=judge, memory=memory, base=base
                )
            except Exception as exc:  # one broken scenario shouldn't hide the others
                result = ScenarioResult(scenario.name)
                result.checks.append(CheckResult(0, "scenario", "fail", repr(exc)[:300]))
            results.append(result)
            _print(result, verbose=args.verbose)
    finally:
        for provider in {id(p): p for p in (speaker, memory, judge) if p is not None}.values():
            await provider.aclose()

    failed = [r for r in results if not r.passed]
    statuses = ("pass", "fail", "skip", "pending", "promote")
    counts = {s: sum(c.status == s for r in results for c in r.checks) for s in statuses}
    usd = sum(r.usd for r in results)
    print(
        f"\n{len(results) - len(failed)}/{len(results)} scenarios passed · "
        f"{counts['pass']} checks passed, {counts['fail']} failed, {counts['skip']} skipped, "
        f"{counts['pending']} pending"
        + (f", {counts['promote']} ready to promote" if counts["promote"] else "")
        + (f" · est. ${usd:.4f}" if args.live else "")
    )
    if args.out:
        args.out.write_text(json.dumps([asdict(r) for r in results], indent=2, default=str))
    return 1 if failed else 0


def _print(result: ScenarioResult, *, verbose: bool) -> None:
    mark = "PASS" if result.passed else "FAIL"
    print(f"{mark}  {result.name}")
    if verbose:
        for who, text in result.transcript:
            print(f"        {text}" if who == "—" else f"        {who}: {text}")
    for check in result.checks:
        if check.status == "pass" and not verbose:
            continue
        detail = f"  ({check.detail})" if check.detail else ""
        print(f"   {check.status:<4} step {check.step} · {check.check}{detail}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
