"""T10, T14, T15: generated results docs, CI workflow and README checks."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_results_md_regenerates_byte_for_byte():
    latest = ROOT / "results" / "latest.json"
    if not latest.exists():
        pytest.skip("no committed results yet: run the real eval first")
    from pica.eval.report import render

    expected = render(json.loads(latest.read_text(encoding="utf-8"))).encode("utf-8")
    assert (ROOT / "docs" / "RESULTS.md").read_bytes() == expected


def test_readme_results_numbers_come_from_latest_json():
    latest = ROOT / "results" / "latest.json"
    block = re.search(r"<!-- results:start -->(.*?)<!-- results:end -->", README, re.S)
    assert block, "README needs the results markers"
    numbers = re.findall(r"\d+(?:\.\d+)?", block.group(1))
    if not latest.exists():
        assert not numbers, "README quotes numbers but there is no results/latest.json"
        return
    from pica.eval.report import render

    generated = render(json.loads(latest.read_text(encoding="utf-8")))
    for number in numbers:
        assert number in generated, f"{number} is not in the generated results"


def test_workflow_is_offline_and_complete():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "-m live" not in text and "pytest.mark.live" not in text
    for needle in ("python -m pytest", "pica.eval.run --fake", "pica.eval.freeze --check", "tsc --noEmit",
                   "next build", "node-version: 22", "python-version: \"3.12\"", "cache:"):
        assert needle in text, needle
    assert "secrets." not in text and "ollama" not in text.lower().replace("pica.eval", "")


def test_readme_commands_reference_existing_entry_points():
    modules = set(re.findall(r"python -m (pica[\w.]*)", README))
    assert {"pica.eval.run", "pica.api", "pica.eval.report"} <= modules
    for module in modules:
        assert importlib.util.find_spec(module) is not None, module
    scripts = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["scripts"]
    for name in re.findall(r"npm run (\w+)", README):
        assert name in scripts, name
    for path in re.findall(r"`((?:scripts|tasks|docs)/[\w./-]+)`", README):
        assert (ROOT / path).exists() or path.endswith("FROZEN.sha256"), path


def test_readme_has_required_sections_and_limitations():
    for heading in ("What it does", "Quickstart", "Architecture", "Beyond the original", "Evaluation", "Limitations"):
        assert re.search(rf"^## {heading}", README, re.M), heading
    assert "Built with AI assistance." in README
    limits = README.split("## Limitations", 1)[1].lower()
    for phrase in ("30 tasks", "15 points", "hand-written templates", "keyword router", "mock tools",
                   "one hardware setup", "temperature-0", "bfcl", "null result", "prompt-injection"):
        assert phrase in limits or phrase in README.lower(), phrase


def test_requirements_are_pinned():
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[\w.]+", line.strip()), line
