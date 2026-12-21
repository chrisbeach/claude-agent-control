"""Every link from one of the documents, or from what install.sh prints, to a file or a heading here finds it."""
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
DOCUMENTS = ["README.md", "CONTRIBUTING.md", "SECURITY.md", "hub/README.md", "firmware/README.md", "desktop/README.md"]


def anchors(path):
    """The headings of a Markdown file as GitHub names them in a link."""
    text = re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE | re.DOTALL)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in re.findall(r"^#+ +(.+?) *$", text, re.MULTILINE)}


def assert_there(base, link):
    page, _, heading = link.partition("#")
    path = (base / page).resolve()
    assert path.exists(), link
    if heading and path.suffix == ".md":
        assert heading in anchors(path), link


@pytest.mark.parametrize("name", DOCUMENTS)
def test_the_documents_links(name):
    path = REPO / name
    for link in re.findall(r"\]\(([^)\s]+)\)", path.read_text(encoding="utf-8")):
        if not re.match(r"[a-z]+:", link):
            assert_there(path if link.startswith("#") else path.parent, link)


def test_the_installers_links():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    links = re.findall(r"^ *more ([\w./#-]+)$|\$DOCS/([\w./#-]+)", text, re.MULTILINE)
    links = [a or b for a, b in links]
    assert len(links) >= 10
    for link in links:
        assert_there(REPO, link)
