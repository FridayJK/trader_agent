"""Structure checks for the standalone 603986 evaluation dossier."""
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
DOSSIER = ROOT / "docs" / "603986-add-evaluation-flow.html"


def test_dossier_is_self_contained_and_has_all_pipeline_views():
    html = DOSSIER.read_text(encoding="utf-8")

    assert "兆易创新" in html and "603986" in html
    for section in ("reading", "glossary", "flow", "steps", "data", "dims", "backtest", "weights", "result", "artifacts", "limits"):
        assert f'id="{section}"' in html
    assert html.count(" data-toc>") == 11
    for dim in ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10"):
        assert f'>{dim}</span>' in html
    # Plain-language rule: shorthand is introduced with a Chinese explanation.
    assert 'class="data glossary"' in html
    assert "排序相关" in html and "原文 Rank IC" in html
    assert "同一天，把各股票的得分从高到低排" in html
    assert "walk-forward" not in html
    # Flow nodes and the three horizon cards are the visual backbone.
    assert html.count('<article class="hcard') == 3
    assert html.count('class="flow-k"') >= 6
    # Entirely offline: no external scripts, styles or images.
    assert "<script src=" not in html
    assert "<link " not in html
    assert "<img " not in html
    # Do not rely on the browser-native dialog that caused the delete bug.
    assert "window.confirm" not in html
    # The user-facing plain-language rule is stored with the project.
    guide = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "所有文档、网页文案、图表标题" in guide
    assert "第一次出现一个必需的专业词或缩写" in guide


def test_publishable_docs_are_compressed_and_have_no_personal_paths():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    personal_root = "/" + "Users" + "/"
    for name in ("README.md", "TESTING.md", "AGENTS.md"):
        assert personal_root not in (ROOT / name).read_text(encoding="utf-8")

    refs = re.findall(r"docs/screenshots/[^)\s]+\.webp", readme)
    assert len(set(refs)) == 17
    assert all((ROOT / ref).is_file() for ref in refs)
    assert not list((ROOT / "docs" / "screenshots").glob("*." + "png"))

    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".venv/", ".pytest_cache/", "data/equity.db", "data/*.log"):
        assert pattern in ignore
