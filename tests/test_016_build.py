"""packaging/build.py puts a release's files in the website's downloads folder."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging"))
import build  # noqa: E402


@pytest.fixture
def made(tmp_path):
    """(files, SHA256SUMS.txt, site folder), as a build leaves them."""
    out, site = tmp_path / "dist", tmp_path / "site"
    out.mkdir()
    (site / "source").mkdir(parents=True)
    (site / "source" / "releases.json").write_text('{"releases": []}', encoding="utf-8")
    files = [out / "Setup.exe", out / "app.zip"]
    for f in files:
        f.write_text("new " + f.name)
    sums = out / "SHA256SUMS.txt"
    sums.write_text("sums")
    return [str(f) for f in files], str(sums), site


def publish(site):
    (site / "source" / "releases.json").write_text(json.dumps({"releases": [{"version": build.VERSION}]}))


def test_copies_into_the_version_folder(made):
    files, sums, site = made
    assert len(build.copy_to_site(files, sums, str(site))) == 3
    folder = site / "downloads" / build.VERSION
    assert sorted(p.name for p in folder.iterdir()) == ["SHA256SUMS.txt", "Setup.exe", "app.zip"]
    assert (folder / "Setup.exe").read_text() == "new Setup.exe"


def test_a_rebuild_before_publishing_replaces_the_files(made):
    files, sums, site = made
    build.copy_to_site(files, sums, str(site))
    with open(files[0], "w") as f:
        f.write("rebuilt")
    build.copy_to_site(files, sums, str(site))
    assert (site / "downloads" / build.VERSION / "Setup.exe").read_text() == "rebuilt"


def test_published_files_are_never_replaced(made):
    files, sums, site = made
    folder = site / "downloads" / build.VERSION
    folder.mkdir(parents=True)
    (folder / "Setup.exe").write_text("published")
    (folder / "SHA256SUMS.txt").write_text("published sums")
    publish(site)
    copied = build.copy_to_site(files, sums, str(site))
    assert [os.path.basename(c) for c in copied] == ["app.zip"]
    assert (folder / "Setup.exe").read_text() == "published"
    assert (folder / "SHA256SUMS.txt").read_text() == "published sums"


def test_a_release_build_needs_the_release_key(monkeypatch):
    from monolog import updates
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", "")
    with pytest.raises(SystemExit, match="newkey"):
        build.check_release_key()
    monkeypatch.setattr(updates.release_key, "PUBLIC_KEY", "AAAA")
    build.check_release_key()


def test_no_website_repository_is_not_an_error(made, tmp_path):
    files, sums, _site = made
    assert build.copy_to_site(files, sums, str(tmp_path / "missing")) == []
    assert not (tmp_path / "missing").exists()
