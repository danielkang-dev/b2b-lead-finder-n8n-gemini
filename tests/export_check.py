#!/usr/bin/env python3
"""The export check: the workflow files in workflows/ are safe to commit and
wired the way the build needs (Gate S step 9; review M4, M7).

Usage:  python3 tests/export_check.py        Exit 0 = every file passes.

For each workflow file listed in workflows/index.txt (and no others):
  * the fixed id and file name match (re-imports update, never duplicate);
  * no pinned data, at the top or on any node (review M4);
  * a file never switches itself on (active false; n8n_import.sh publishes);
  * credentials are references only: id and name, no values;
  * every workflow but the error workflow has the error workflow attached;
  * only the test workflow and the MCP tool's start_search (session 4) may
    call the pipeline, and every other workflow
    started by another one (a sub-workflow) names its callers, all of them
    workflows of this build (Phase 2 step 5);
  * the time limit (open item 9, Daniel, 13 Nov 2026): every workflow that
    starts the main pipeline carries 45 minutes (2700 s). n8n enforces only the
    starting workflow's limit, not a sub-workflow's (tests/timeout_case.py, 14
    Nov 2026), so the limit lives on the front ends. "Starts" counts any chain
    of calls (an Execute Workflow or an MCP tool node), so the MCP tool's own
    workflow is held to it as well as start_search (code review, 16 Nov 2026);
    a fault case shows a missing limit there is caught. The probe that tests it
    has a few seconds.
Secrets in any form are also caught by the gitleaks scan (check 1).
Prints paths, ids and node names only. Standard library only.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / "workflows"
ERROR_WF = "LgErrorWorkflow1"
SUB_TRIGGER = "n8n-nodes-base.executeWorkflowTrigger"
TIME_LIMIT_S = 2700  # 45 minutes (open item 9, Daniel, 13 Nov 2026)
PIPELINE = "LgMainPipeline01"
PROBE = "LgTimeoutProbe01"
# file name -> id, from workflows/index.txt (the one list of workflows).
EXPECTED = {f: i for i, f in (line.split()[:2] for line in (WORKFLOWS / "index.txt").read_text(encoding="utf-8")
                               .splitlines() if line.strip() and not line.lstrip().startswith("#"))}


CALLER_NODES = ("n8n-nodes-base.executeWorkflow", "@n8n/n8n-nodes-langchain.toolWorkflow")


def calls(wf):
    """The ids of the workflows this one calls (Execute Workflow and MCP tool nodes)."""
    return {(n.get("parameters", {}).get("workflowId") or {}).get("value")
            for n in wf.get("nodes", []) if n.get("type") in CALLER_NODES} - {None}


def starters(workflows):
    """The ids of the workflows that start the main pipeline, directly or through other workflows."""
    found, grew = set(), True
    while grew:
        grew = False
        for wf_id, wf in workflows.items():
            if wf_id not in found and calls(wf) & (found | {PIPELINE}):
                found.add(wf_id)
                grew = True
    return found


def load(path, problems):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        problems.append(f"{path.name}: not readable as JSON ({type(err).__name__})")
        return None


def check(name, wf, wf_id, starts_pipeline, problems):
    if wf.get("id") != wf_id:
        problems.append(f"{name}: id {wf.get('id')!r}, expected {wf_id}")
    if wf.get("pinData"):
        problems.append(f"{name}: has pinned data")
    if wf.get("active") is not False:
        problems.append(f"{name}: active must be false in the file")
    for node in wf.get("nodes", []):
        if "pinData" in node:
            problems.append(f"{name}: node {node.get('name')!r} has pinned data")
        for kind, cred in (node.get("credentials") or {}).items():
            if not isinstance(cred, dict) or set(cred) - {"id", "name"}:
                problems.append(f"{name}: node {node.get('name')!r} credential {kind} holds more than id and name")
    settings = wf.get("settings") or {}
    if starts_pipeline and settings.get("executionTimeout") != TIME_LIMIT_S:
        problems.append(f"{name}: starts the main pipeline, so its time limit must be {TIME_LIMIT_S} s "
                        f"(got {settings.get('executionTimeout')})")
    if wf_id == PROBE and not (isinstance(settings.get("executionTimeout"), int)
                               and 1 <= settings["executionTimeout"] <= 10):
        problems.append(f"{name}: the time limit probe must have a time limit of a few seconds")
    if wf_id != ERROR_WF and settings.get("errorWorkflow") != ERROR_WF:
        problems.append(f"{name}: error workflow not attached")
    if wf_id == ERROR_WF and settings.get("errorWorkflow"):
        problems.append(f"{name}: the error workflow mustn't have an error workflow of its own")
    if wf_id == PIPELINE and (settings.get("callerPolicy") != "workflowsFromAList"
                              or settings.get("callerIds") != "LgTestWebhook001,LgMcpStart000001"):
        problems.append(f"{name}: only the test workflow and the MCP tool's start_search may call the pipeline")
    elif any(n.get("type") == SUB_TRIGGER for n in wf.get("nodes", [])):
        callers = [c.strip() for c in str(settings.get("callerIds") or "").split(",") if c.strip()]
        if settings.get("callerPolicy") != "workflowsFromAList" or not callers:
            problems.append(f"{name}: a sub-workflow must name the workflows that may call it")
        elif set(callers) - set(EXPECTED.values()) or wf_id in callers:
            problems.append(f"{name}: callers {callers} include one that isn't another workflow of this build")


def main():
    problems = []
    found = sorted(p.name for p in WORKFLOWS.glob("*.json"))
    if found != sorted(EXPECTED):
        problems.append(f"workflows/ holds {found}, expected {sorted(EXPECTED)}")
    loaded = {}
    for file_name, wf_id in EXPECTED.items():
        path = WORKFLOWS / file_name
        if path.exists():
            wf = load(path, problems)
            if wf is not None:
                loaded[wf_id] = (file_name, wf)
    start = starters({i: wf for i, (_, wf) in loaded.items()})
    for wf_id, (file_name, wf) in loaded.items():
        check(file_name, wf, wf_id, wf_id in start, problems)
    # Fault case (code review, 16 Nov 2026): the MCP tool's workflow with its limit taken out must be caught.
    if "LgMcpTool0000001" in loaded:
        name, wf = loaded["LgMcpTool0000001"]
        bad = json.loads(json.dumps(wf))
        bad.setdefault("settings", {}).pop("executionTimeout", None)
        caught = []
        check(name, bad, "LgMcpTool0000001", "LgMcpTool0000001" in start, caught)
        if not any("time limit must be" in c for c in caught):
            problems.append("fault case: the MCP tool's workflow without its time limit wasn't caught")
        else:
            print("  fault case caught: the MCP tool's workflow without its 2700 s limit")
    for p in problems:
        print(f"  - {p}")
    if problems:
        print(f"Export check failed: {len(problems)} problem(s).")
        return 1
    print(f"Export check passed: {len(EXPECTED)} workflow files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
