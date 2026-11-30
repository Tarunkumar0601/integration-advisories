#!/usr/bin/env python3
"""Refresh catalog.json from the package registries and watch provider docs.

* ``latest`` of every SDK package: PyPI, npm, Packagist, Maven Central,
  RubyGems, NuGet, Go module proxy (stable releases only).
* Go modules: probes ``/vN+1`` so a new major module path is picked up.
* ``latest`` of APIs that declare a ``latest_source`` (e.g. Stripe).
* ``watch_urls``: normalised page hash compared with state.json, so a changed
  changelog/deprecation page becomes an issue for a human to triage.

Standard library only, so it runs anywhere without installing anything.
Writes ``changes.json`` describing what changed (consumed by the workflow).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

TIMEOUT = 20
UA = "integration-advisories-watcher/1.0 (+https://github.com/Tarunkumar0601/integration-advisories)"
STABLE = re.compile(r"^v?\d+(\.\d+)*$")


class NotFound(Exception):
	pass


def fetch(url: str, accept: str = "application/json") -> bytes:
	request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
	try:
		with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - fixed https registries
			return response.read(20 * 1024 * 1024)
	except urllib.error.HTTPError as exc:
		if exc.code in (404, 410):
			raise NotFound(url) from exc
		raise


def fetch_json(url: str):
	return json.loads(fetch(url))


def _num_key(v: str):
	return tuple(int(x) for x in re.findall(r"\d+", v))


# ----------------------------------------------------------------- registries


def latest_pypi(name: str) -> str:
	data = fetch_json(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json")
	stable = [
		v
		for v, files in data["releases"].items()
		if STABLE.match(v) and files and not all(f.get("yanked") for f in files)
	]
	return max(stable, key=_num_key) if stable else data["info"]["version"]


def latest_npm(name: str) -> str:
	return fetch_json(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}/latest")["version"]


def latest_packagist(name: str) -> str:
	data = fetch_json(f"https://repo.packagist.org/p2/{name}.json")
	versions = [
		p["version"].lstrip("v") for p in data["packages"].get(name, []) if STABLE.match(p["version"])
	]
	if not versions:
		raise NotFound(name)
	return max(versions, key=_num_key)


def latest_maven(name: str) -> str:
	group, artifact = name.split(":", 1)
	url = f"https://repo1.maven.org/maven2/{group.replace('.', '/')}/{artifact}/maven-metadata.xml"
	root = ET.fromstring(fetch(url, accept="application/xml"))  # noqa: S314 - Maven Central metadata
	versions = [v.text for v in root.iter("version") if v.text and STABLE.match(v.text)]
	if not versions:
		raise NotFound(name)
	return max(versions, key=_num_key)


def latest_rubygems(name: str) -> str:
	versions = fetch_json(f"https://rubygems.org/api/v1/versions/{urllib.parse.quote(name)}.json")
	stable = [v["number"] for v in versions if not v.get("prerelease") and STABLE.match(v["number"])]
	if not stable:
		raise NotFound(name)
	return max(stable, key=_num_key)


def latest_nuget(name: str) -> str:
	data = fetch_json(f"https://api.nuget.org/v3-flatcontainer/{name.lower()}/index.json")
	stable = [v for v in data["versions"] if STABLE.match(v)]
	if not stable:
		raise NotFound(name)
	return max(stable, key=_num_key)


def _go_escape(module: str) -> str:
	return re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), module)


def _go_latest_raw(module: str) -> str:
	return fetch_json(f"https://proxy.golang.org/{_go_escape(module)}/@latest")["Version"]


def latest_go(name: str) -> tuple[str, str]:
	"""Returns (module path, version); follows new major module paths."""
	m = re.match(r"^(.*?)(?:/v(\d+))?$", name)
	base, major = m.group(1), int(m.group(2) or 1)
	module, version = name, _go_latest_raw(name).lstrip("v")
	for nxt in range(max(major, 1) + 1, max(major, 1) + 20):
		try:
			version = _go_latest_raw(f"{base}/v{nxt}").lstrip("v")
			module = f"{base}/v{nxt}"
		except NotFound:
			break
	return module, version


REGISTRIES = {
	"PyPI": latest_pypi,
	"npm": latest_npm,
	"Packagist": latest_packagist,
	"Maven": latest_maven,
	"RubyGems": latest_rubygems,
	"NuGet": latest_nuget,
}


# --------------------------------------------------------------------- update


def normalise_page(raw: bytes) -> str:
	text = raw.decode("utf-8", errors="ignore")
	text = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", text)
	text = re.sub(r"(?s)<[^>]+>", " ", text)
	text = html.unescape(text)
	return re.sub(r"\s+", " ", text).strip()


def update(catalog: dict, state: dict) -> dict:
	changes = {"packages": [], "apis": [], "pages": [], "errors": []}
	for provider in catalog["providers"]:
		for pkg in provider.get("packages", []):
			eco, name = pkg["ecosystem"], pkg["name"]
			try:
				if eco == "Go":
					module, latest = latest_go(name)
					if module != name:
						changes["packages"].append(
							{"provider": provider["id"], "ecosystem": eco, "name": name, "renamed_to": module}
						)
						pkg["name"] = module
				else:
					latest = REGISTRIES[eco](name)
			except NotFound:
				changes["errors"].append(f"{provider['id']}: {eco}:{name} not found in registry")
				continue
			except Exception as exc:  # network hiccups must not lose the other results
				changes["errors"].append(f"{provider['id']}: {eco}:{name}: {exc}")
				continue
			previous = pkg.get("latest")
			if latest != previous:
				major = bool(previous) and _num_key(latest)[:1] != _num_key(previous)[:1]
				changes["packages"].append(
					{
						"provider": provider["id"],
						"ecosystem": eco,
						"name": pkg["name"],
						"from": previous,
						"to": latest,
						"major": major,
					}
				)
				pkg["latest"] = latest
		for api in provider.get("apis", []):
			source = api.get("latest_source")
			if not source:
				continue
			try:
				m = re.search(
					source["regex"], fetch(source["url"], accept="text/plain").decode("utf-8", "ignore")
				)
			except Exception as exc:
				changes["errors"].append(f"{provider['id']}: api {api['id']}: {exc}")
				continue
			if m and m.group(1) != api.get("latest"):
				changes["apis"].append(
					{
						"provider": provider["id"],
						"api": api["id"],
						"from": api.get("latest"),
						"to": m.group(1),
					}
				)
				api["latest"] = m.group(1)
		for url in provider.get("watch_urls", []):
			try:
				digest = hashlib.sha256(normalise_page(fetch(url, accept="text/html")).encode()).hexdigest()
			except Exception as exc:
				changes["errors"].append(f"{provider['id']}: watch {url}: {exc}")
				continue
			if state.get(url) and state[url] != digest:
				changes["pages"].append(
					{"provider": provider["id"], "category": provider["category"], "url": url}
				)
			state[url] = digest
	return changes


def main(argv: list[str] | None = None) -> int:
	here = Path(__file__).resolve().parent.parent
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--catalog", type=Path, default=here / "catalog.json")
	parser.add_argument("--state", type=Path, default=here / "state.json")
	parser.add_argument("--changes", type=Path, default=here / "changes.json")
	parser.add_argument("--dry-run", action="store_true", help="print changes without writing files")
	parser.add_argument("--strict", action="store_true", help="exit 1 if any package could not be resolved")
	args = parser.parse_args(argv)

	catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
	state = json.loads(args.state.read_text(encoding="utf-8")) if args.state.exists() else {}
	changes = update(catalog, state)

	print(json.dumps(changes, indent=2))
	if not args.dry_run:
		if changes["packages"] or changes["apis"]:
			catalog["generated"] = date.today().isoformat()
		args.catalog.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
		args.state.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
		args.changes.write_text(json.dumps(changes, indent=2) + "\n", encoding="utf-8")
	return 1 if args.strict and changes["errors"] else 0


if __name__ == "__main__":
	sys.exit(main())
