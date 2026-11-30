import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_latest as w  # noqa: E402


def catalog():
	return {
		"schema_version": "1.0",
		"providers": [
			{
				"id": "stripe",
				"name": "Stripe",
				"category": "Payments",
				"packages": [
					{"ecosystem": "PyPI", "name": "stripe", "latest": "16.0.0"},
					{"ecosystem": "Go", "name": "github.com/stripe/stripe-go/v82", "latest": "82.0.0"},
					{"ecosystem": "npm", "name": "does-not-exist"},
				],
				"apis": [
					{
						"id": "core",
						"latest": "2026-01-01.a",
						"latest_source": {"url": "https://x/api.py", "regex": 'CURRENT = "([^"]+)"'},
					}
				],
				"watch_urls": ["https://docs/changelog"],
			}
		],
	}


@pytest.fixture
def offline(monkeypatch):
	pages = {"https://docs/changelog": b"<html><script>x=1</script><p>Changelog v1</p></html>"}

	def fake_fetch(url, accept="application/json"):
		if url == "https://x/api.py":
			return b'CURRENT = "2026-11-18.endive"'
		if url in pages:
			return pages[url]
		raise AssertionError(url)

	def fake_go(module):
		known = {
			"github.com/stripe/stripe-go/v82": "v82.5.0",
			"github.com/stripe/stripe-go/v83": "v83.0.0",
			"github.com/stripe/stripe-go/v84": "v84.1.0",
		}
		if module not in known:
			raise w.NotFound(module)
		return known[module]

	def fake_npm(name):
		raise w.NotFound(name)

	monkeypatch.setattr(w, "fetch", fake_fetch)
	monkeypatch.setattr(w, "_go_latest_raw", fake_go)
	monkeypatch.setitem(w.REGISTRIES, "PyPI", lambda name: "17.1.0")
	monkeypatch.setitem(w.REGISTRIES, "npm", fake_npm)
	return pages


def test_update_packages_go_major_and_api(offline):
	cat, state = catalog(), {}
	changes = w.update(cat, state)
	pkgs = cat["providers"][0]["packages"]
	assert pkgs[0]["latest"] == "17.1.0"
	assert pkgs[1]["name"] == "github.com/stripe/stripe-go/v84" and pkgs[1]["latest"] == "84.1.0"
	assert cat["providers"][0]["apis"][0]["latest"] == "2026-11-18.endive"
	assert any(c.get("renamed_to") == "github.com/stripe/stripe-go/v84" for c in changes["packages"])
	assert {
		"provider": "stripe",
		"ecosystem": "PyPI",
		"name": "stripe",
		"from": "16.0.0",
		"to": "17.1.0",
		"major": True,
	} in changes["packages"]
	assert changes["errors"] == ["stripe: npm:does-not-exist not found in registry"]
	assert changes["pages"] == []  # first sight only records the hash
	assert "https://docs/changelog" in state


def test_page_change_detected_but_script_noise_ignored(offline):
	state = {}
	w.update(catalog(), state)
	offline["https://docs/changelog"] = b"<html><script>x=2</script><p>Changelog v1</p></html>"
	assert w.update(catalog(), state)["pages"] == []
	offline["https://docs/changelog"] = b"<html><p>Changelog v2: API 2015 deprecated</p></html>"
	assert w.update(catalog(), state)["pages"] == [
		{"provider": "stripe", "category": "Payments", "url": "https://docs/changelog"}
	]


def test_main_writes_files_and_strict(offline, tmp_path):
	cat_path = tmp_path / "catalog.json"
	cat_path.write_text(json.dumps(catalog()))
	args = [
		"--catalog",
		str(cat_path),
		"--state",
		str(tmp_path / "s.json"),
		"--changes",
		str(tmp_path / "c.json"),
	]
	assert w.main(args) == 0
	assert json.loads(cat_path.read_text())["generated"]
	assert json.loads((tmp_path / "c.json").read_text())["errors"]
	assert w.main([*args, "--strict"]) == 1


def test_dry_run_writes_nothing(offline, tmp_path):
	cat_path = tmp_path / "catalog.json"
	original = json.dumps(catalog())
	cat_path.write_text(original)
	w.main(["--catalog", str(cat_path), "--state", str(tmp_path / "s.json"), "--dry-run"])
	assert cat_path.read_text() == original and not (tmp_path / "s.json").exists()
