"""Check scanner coverage and compare findings without printing source or secrets."""

import json
import re
import shutil
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path


def python_pins(lock):
    # Include every platform in the universal lock, even on a Linux runner.
    pins = set()
    for line in lock.read_text().splitlines():
        spec = line.strip()
        if not spec or spec.startswith(("#", "--hash=sha256:")):
            continue
        pin = spec.split(";")[0].rstrip(" \\")
        if not re.fullmatch(r"[\w.-]+==[\w.+-]+", pin):
            raise ValueError("unrecognized dependency")
        pins.add(pin.lower())
    if not pins:
        raise ValueError("empty lock")
    return pins


def packages(tree):
    lock = json.loads((tree / "frontend/package-lock.json").read_text())
    npm = set()
    for path, entry in lock["packages"].items():
        if not path:
            continue
        name = path.split("node_modules/")[-1]
        if not path.startswith("node_modules/") or entry.get("name", name) != name:
            raise ValueError("unrecognized npm dependency")
        npm.add((name, entry["version"]))
    if not npm:
        raise ValueError("empty npm lock")
    pins = python_pins(tree / "requirements.lock") | python_pins(
        tree / "requirements-dev.lock"
    )
    return {
        "requirements.txt": {tuple(pin.split("==")) for pin in pins},
        "package-lock.json": npm,
    }


def prepare(tree, destination):
    pins = packages(tree)["requirements.txt"]
    (destination / "requirements.txt").write_text(
        "".join(f"{n}=={v}\n" for n, v in sorted(pins))
    )
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(tree / "frontend" / name, destination / name)

    for path, body in scripts_in(tree):
        with path.open("x") as out:
            out.write(body)


class ScriptParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.active = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.active = True
            self.blocks.append("")

    def handle_data(self, data):
        if self.active:
            self.blocks[-1] += data

    def handle_endtag(self, tag):
        if tag == "script":
            if not self.active:
                raise ValueError("unmatched Svelte script end")
            self.active = False


def scripts_in(tree):
    # Semgrep CE needs standalone script files. Reject skipped or unpaired tags.
    for component in tree.rglob("*.svelte"):
        source = component.read_text()
        parser = ScriptParser()
        parser.feed(source)
        parser.close()
        scripts = parser.blocks
        if parser.active or len(re.findall(r"</?script\b", source, re.I)) != 2 * len(scripts):
            raise ValueError("incomplete Svelte script")
        for index, body in enumerate(scripts):
            if body.strip():
                yield component.with_suffix(f".svelte.inline{index}.ts"), body


def inventory(report, tree):
    pending = packages(tree)
    production = python_pins(tree / "requirements.lock")
    findings = Counter()
    count = 0
    for target in report["Results"]:
        name = Path(target["Target"]).name
        scanned = {(p["Name"], p["Version"]) for p in target["Packages"]}
        if pending.pop(name, None) != scanned:
            raise ValueError("incomplete dependency scan")
        count += len(scanned)
        findings.update(
            (
                name,
                item["PkgName"],
                item["VulnerabilityID"],
                item["Severity"],
                name == "requirements.txt"
                and f"{item['PkgName']}=={item['InstalledVersion']}" in production,
            )
            for item in target.get("Vulnerabilities", [])
            if item["Severity"] in ("HIGH", "CRITICAL")
        )
    if pending:
        raise ValueError("incomplete dependency scan")
    return findings, count


def code(report, tree):
    required = {
        str(f.relative_to(tree))
        for f in tree.rglob("*")
        if f.suffix
        in {".py", ".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx", ".mts", ".cts"}
        and f.is_file()
        and f.stat().st_size
    }
    for path, body in scripts_in(tree):
        if not path.is_file() or path.read_text() != body:
            raise ValueError("incomplete Svelte source scan")
    required.update(
        str(f.relative_to(tree))
        for f in (tree / ".github").rglob("*")
        if f.suffix in {".yaml", ".yml"} and f.is_file()
    )
    scanned = {
        p.removeprefix("/src/").removeprefix("./") for p in report["paths"]["scanned"]
    }
    if report["errors"] or not required or not required <= scanned:
        raise ValueError("incomplete source scan")
    # Community builds can redact extra.lines to a constant. Compare the matched bytes.
    findings = Counter()
    for item in report["results"]:
        path = item["path"].removeprefix("/src/").removeprefix("./")
        if path not in required or item["extra"]["severity"] != "ERROR":
            raise ValueError("unexpected source finding")
        data = (tree / path).read_bytes()
        start, end = item["start"]["offset"], item["end"]["offset"]
        if not 0 <= start < end <= len(data):
            raise ValueError("invalid match range")
        findings[item["check_id"], path, data[start:end]] += 1
    return findings, len(scanned)


def secrets(report, _tree=None):
    if not isinstance(report, list):
        raise ValueError("invalid secret report")
    return Counter((item["RuleID"], item["File"]) for item in report), "tree"


def compare(directory):
    added = 0
    for name, parse in (("Gitleaks", secrets), ("Trivy", inventory), ("Semgrep", code)):
        old, new = (
            parse(
                json.loads((directory / f"{side}-{name}.json").read_text()),
                directory.parent / side,
            )
            for side in ("base", "merge")
        )
        delta = sum((new[0] - old[0]).values())
        print(
            f"- {name} existing {sum(old[0].values())}, introduced {delta}, scanned {old[1]} → {new[1]}"
        )
        added += delta
    history, _ = secrets(json.loads((directory / "history.json").read_text()))
    print(f"- Gitleaks history matches {sum(history.values())}")
    return added + sum(history.values())


if __name__ == "__main__":
    try:
        if sys.argv[1] == "prepare":
            prepare(Path(sys.argv[2]), Path(sys.argv[3]))
        elif sys.argv[1] == "compare":
            sys.exit(1 if compare(Path(sys.argv[2])) else 0)
        else:
            sys.exit("Unknown scanner command")
    except (KeyError, TypeError, ValueError, OSError):
        sys.exit("Incomplete scanner input or report")
