"""CLI: python -m review_agent <diff> [--live] [--accept-all|--reject-all] [--out run_record.json]

Runs the human accept/reject gate at the graph's interrupt and writes the JSON run record.
"""

import argparse
import json
import logging
import sys
import time

from dotenv import load_dotenv
from langgraph.types import Command

from review_agent.graph import build_graph
from review_agent.model import FakeModel, LiveModel

logger = logging.getLogger(__name__)


def decide(findings, accept_all, reject_all):
    """The human gate: one accept/reject per finding. Flags skip the prompts; a non-interactive stdin
    with no flag HOLDS (rejects) all, so nothing is accepted without a human or an explicit --accept-all."""
    auto_hold = not sys.stdin.isatty() and not (accept_all or reject_all)
    if accept_all or reject_all or auto_hold:
        if auto_hold:
            logger.warning("non-interactive input and no flag — holding all findings; pass --accept-all to accept")
        return [accept_all] * len(findings)  # accept only on explicit --accept-all; reject_all and auto_hold → False

    decisions = []
    for f in findings:
        print("\n[%d/%d] %s/%s  %s:L%d  (%s)\n    %s" % (
            f["index"] + 1, len(findings), f["severity"], f["category"],
            f["file"], f["line"], f["source"], f["rationale"]))
        while True:
            choice = input("  accept? [y]es/[n]o/[A]ll/[R]eject-all: ").strip()
            if choice in ("y", "n", "A", "R"):
                break
        if choice == "A":
            return decisions + [True] * (len(findings) - len(decisions))
        if choice == "R":
            return decisions + [False] * (len(findings) - len(decisions))
        decisions.append(choice == "y")
    return decisions


def main():
    load_dotenv()  # auto-load API keys from a .env file; a real exported var still wins
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # AI text is arbitrary unicode; don't die on Windows cp1252
    parser = argparse.ArgumentParser(prog="review-agent", description="Bounded, human-gated code review.")
    parser.add_argument("diff", help="Path to a unified diff file.")
    parser.add_argument("--live", action="store_true", help="Use a real model (needs the matching API key).")
    parser.add_argument("--provider", choices=["anthropic", "openai"], default="anthropic",
                        help="Which model to use with --live (default: anthropic).")
    parser.add_argument("--accept-all", action="store_true", help="Skip the gate, accept every finding.")
    parser.add_argument("--reject-all", action="store_true", help="Skip the gate, reject every finding.")
    parser.add_argument("--out", default="run_record.json", help="Where to write the JSON run record.")
    parser.add_argument("--verbose", action="store_true", help="Log diagnostics at DEBUG (default: WARNING).")
    args = parser.parse_args()

    # Diagnostics/errors go to stderr via logging; program output (the comment) and the gate stay on stdout.
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(message)s", stream=sys.stderr)

    # Mock by default (offline, no key); --live builds a real model and fails closed (exit 2) on a missing key.
    try:
        model = LiveModel(args.provider) if args.live else FakeModel()
    except RuntimeError as e:
        logger.error("%s", e)
        return 2

    with open(args.diff, encoding="utf-8") as f:
        diff_text = f.read()

    started = time.time()
    graph = build_graph(model)
    config = {"configurable": {"thread_id": "cli"}}  # checkpointer key — same id lets the resume find the paused run
    result = graph.invoke({"diff_text": diff_text}, config)

    # Graph pauses at the human gate; collect decisions and resume the same run with Command(resume=...).
    if result.get("__interrupt__"):
        findings = result["__interrupt__"][0].value["findings"]
        result = graph.invoke(Command(resume=decide(findings, args.accept_all, args.reject_all)), config)

    record = result["run_record"]
    record["elapsed_seconds"] = round(time.time() - started, 3)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)

    print(result["comment"])
    logger.info("run record: %s (%d finding(s), %d accepted, model=%s)",
                args.out, record["findings_total"], record["accepted"], record["model"])
    return 1 if record["failure"] else 0
