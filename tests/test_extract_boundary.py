"""The recipe extractor must have no way to receive document text.

Checked by reading the source: nothing under wiki/extract imports DocWiki
code, and nothing outside wiki/extract/claude.py imports the Claude SDK."""
import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent / "wiki"
FORBIDDEN_IN_EXTRACT = ("docwiki", "documents", "mirror", "ask", "drafts")


def imports_of(path: Path) -> set[str]:
    """Every module a file imports, as dotted names resolved inside the package."""
    names: set[str] = set()
    package = list(path.relative_to(ROOT.parent).with_suffix("").parts[:-1])
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            names.add(module)
            names.update(f"{module}.{a.name}" for a in node.names)
    return names


def test_extractor_imports_nothing_from_docwiki():
    for path in (ROOT / "extract").rglob("*.py"):
        for name in imports_of(path):
            parts = name.lower().split(".")
            assert not any(bad in parts for bad in FORBIDDEN_IN_EXTRACT), \
                f"{path.name} imports {name}"
        source = path.read_text().lower()
        assert "docwiki_url" not in source and "docwiki_token" not in source, path.name


def test_only_one_file_talks_to_claude():
    allowed = ROOT / "extract" / "claude.py"
    for path in ROOT.rglob("*.py"):
        uses = any(n == "anthropic" or n.startswith("anthropic.") for n in imports_of(path))
        if path in (allowed, ROOT / "extract" / "imports.py"):
            continue     # imports.py names the SDK's error classes only
        assert not uses, f"{path.relative_to(ROOT)} imports the Claude SDK"
    assert "messages.create" not in (ROOT / "extract" / "imports.py").read_text()


def test_the_one_call_takes_photos_and_text_only():
    import inspect
    from wiki.extract import claude
    assert list(inspect.signature(claude.read_recipe).parameters) == \
        ["client", "model", "photos", "text"]
    assert list(inspect.signature(claude.build_content).parameters) == ["photos", "text"]
