"""Bonus B3: Offline vs Live comparison demo (sanitized, never prints secrets)."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import tempfile
import time

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from benchmark import recall_points
from config import load_config


SCENARIO_TURNS = [
    "Mình tên là Minh Thư, đang sống ở Đà Nẵng và làm backend engineer.",
    "Mình đính chính một chút: mình không còn ở Đà Nẵng, giờ mình chuyển sang sống ở Huế và đổi sang làm MLOps engineer.",
    "Hà Nội chỉ là nơi đi họp, còn product manager chỉ là câu đùa thôi.",
]
RECALL_QUESTION = "Sang phiên mới rồi: mình tên gì, hiện tại đang sống ở đâu và làm nghề gì?"
EXPECTED = ["Minh Thư", "Huế", "MLOps engineer"]
FORBIDDEN = ["Đà Nẵng", "Hà Nội", "product manager", "backend engineer"]


def _run_pair(mode_label: str, force_offline: bool, base_config) -> list[list[object]]:
    rows: list[list[object]] = []
    with tempfile.TemporaryDirectory(prefix=f"memory_lab_{mode_label}_") as tmp_dir:
        cfg = replace(base_config, state_dir=Path(tmp_dir))
        agents = [
            ("Baseline", BaselineAgent(cfg, force_offline=force_offline)),
            ("Advanced", AdvancedAgent(cfg, force_offline=force_offline)),
        ]
        for name, agent in agents:
            t0 = time.perf_counter()
            for turn in SCENARIO_TURNS:
                agent.reply("demo_user", "train_thread", turn)
            recall_result = agent.reply("demo_user", "fresh_recall_thread", RECALL_QUESTION)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

            answer = str(recall_result.get("response", "")).replace("\n", " ").strip()
            score = recall_points(answer, EXPECTED)
            leaked_old = any(bad.casefold() in answer.casefold() for bad in FORBIDDEN)

            total_agent_tokens = agent.token_usage("train_thread") + agent.token_usage("fresh_recall_thread")
            total_prompt_tokens = (
                agent.prompt_token_usage("train_thread") + agent.prompt_token_usage("fresh_recall_thread")
            )
            rows.append(
                [
                    mode_label,
                    name,
                    recall_result.get("mode", mode_label),
                    total_agent_tokens,
                    total_prompt_tokens,
                    f"{score:.2f}",
                    "No" if not leaked_old else "Yes",
                    agent.memory_file_size("demo_user"),
                    elapsed_ms,
                    answer[:140] + ("..." if len(answer) > 140 else ""),
                ]
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline vs Live comparison demo")
    parser.add_argument("--model", default=None, help="Optional model name override")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    config = load_config(root)
    if args.model:
        config = replace(config, model=replace(config.model, model_name=args.model))

    print(f"Provider: {config.model.provider} | Model: {config.model.model_name} | Live enabled: {config.live_mode}")
    if not config.live_mode:
        print("Live mode is disabled (missing credentials or LAB_FORCE_OFFLINE=1). Running offline comparison only.")

    all_rows = _run_pair("offline", True, config)
    if config.live_mode:
        all_rows.extend(_run_pair("live", False, config))

    headers = [
        "Run",
        "Agent",
        "Mode",
        "Agent tokens",
        "Prompt tokens",
        "Recall",
        "Leaked old/noise?",
        "Memory (bytes)",
        "Latency (ms)",
        "Recall response (preview)",
    ]
    print()
    print(tabulate(all_rows, headers=headers, tablefmt="github"))


if __name__ == "__main__":
    main()
