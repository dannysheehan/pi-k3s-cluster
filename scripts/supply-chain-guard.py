#!/usr/bin/env python3
"""Fail if Ansible dependencies, GitHub Actions, or container images are unpinned."""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from workflow_pins import check_workflow

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ["requirements.yml", "molecule/infra_prep_docker/collections.yml"]
errors = []


def fail(f, n, msg):
    errors.append(f"{f}:{n}: {msg}")


def tracked():
    if (ROOT / ".git").exists():
        out = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
        return [p for p in out.decode().split("\0") if p]
    return sorted(str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file())


files = tracked()
texts = {}
for f in files:
    p = ROOT / f
    if p.is_symlink() or not p.is_file():
        continue
    try:
        texts[f] = p.read_text()
    except UnicodeDecodeError:
        pass


def fnmatch_renovate(pattern, f):
    if pattern.startswith("/") and pattern.endswith("/"):
        return re.search(pattern[1:-1], f) is not None
    return pattern == f


config = None
for name in ("renovate.json", ".github/renovate.json"):
    if name in texts:
        config = json.loads(texts[name])
        break
if config is None:
    errors.append("renovate.json: missing Renovate configuration")
    config = {}

# Find declared requirement files and any additional files used by install commands.
requirements = set(REQUIRED)
for f, text in texts.items():
    base = os.path.basename(f)
    if re.fullmatch(r"(galaxy|requirements)(\.ansible)?\.ya?ml", base):
        if re.search(r"(?m)^(collections|roles|dependencies):", text):
            requirements.add(f)
    if f.endswith(".md") or f == "scripts/supply-chain-guard.py":
        continue
    logical = text.replace("\\\n", " ")
    for m in re.finditer(
        r"ansible-galaxy\s+(?:(collection|role)\s+)?(?:install|i)\b([^\n]*)", logical
    ):
        args = m.group(2)
        line = logical[: m.start()].count("\n") + 1
        line_start = logical.rfind("\n", 0, m.start()) + 1
        if logical[line_start : m.start()].lstrip().startswith("#"):
            continue
        try:
            tokens = shlex.split(args, comments=True)
        except ValueError:
            tokens = args.split()
        refs = []
        direct = []
        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t in ("&&", ";", "||", "|"):
                break
            if t in ("-r", "--requirements-file") and i + 1 < len(tokens):
                refs.append(tokens[i + 1])
                i += 2
                continue
            if t.startswith("--requirements-file="):
                refs.append(t.split("=", 1)[1])
            elif t in ("-p", "--collections-path", "--roles-path", "-s", "--server"):
                i += 1
            elif not t.startswith("-"):
                direct.append(t)
            i += 1
        if direct:
            fail(f, line, "direct ansible-galaxy install; use a pinned requirements file")
        for ref in refs:
            if "$" in ref:
                candidates = [
                    x
                    for x in files
                    if os.path.basename(x) == os.path.basename(ref)
                    and x.startswith(os.path.dirname(f) + "/")
                ]
                if not candidates:
                    fail(f, line, f"cannot resolve requirements file {ref}")
                requirements.update(candidates)
            else:
                requirements.add(os.path.normpath(ref))
        if "--no-deps" not in tokens and "-n" not in tokens:
            fail(
                f,
                line,
                "add --no-deps so Ansible cannot fetch undeclared dependencies from Galaxy",
            )


def check_requirements(f):
    if f not in texts:
        fail(f, 1, "required requirements file is missing or untracked")
        return
    text = texts[f]
    section = None
    entries = []
    if os.path.basename(f).startswith("galaxy."):
        # galaxy.yml dependency maps are not used by these repositories.
        m = re.search(r"(?m)^dependencies:[ \t]*(.*)$", text)
        if m and m.group(1).strip() not in ("{}", ""):
            fail(f, 1, "unsupported galaxy.yml dependencies")
        elif m and not m.group(1).strip():
            rest = text[m.end() :].splitlines()[1:]
            for l in rest:
                if l.strip() and not l.lstrip().startswith("#"):
                    if l[0].isspace():
                        fail(f, 1, "unsupported galaxy.yml dependencies")
                    break
        return
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s == "---" or s.startswith("#"):
            continue
        m = re.fullmatch(r"(collections|roles):(?:\s*\[\])?", line)
        if m:
            section = m.group(1)
            continue
        m = re.fullmatch(r"  - (name|src):\s*(.+)", line)
        if m and section:
            entries.append(
                {
                    "section": section,
                    "line": n,
                    m.group(1): m.group(2).strip().strip("\"'"),
                }
            )
            continue
        m = re.fullmatch(r"    (name|src|type|version|scm):\s*(.+)", line)
        if m and entries:
            value = m.group(2).strip()
            q = re.match(r"""(["'])(.*?)\1(?:\s+#.*)?$""", value)
            value = q.group(2) if q else value.split(" #", 1)[0].strip()
            if m.group(1) in entries[-1]:
                fail(f, n, "duplicate field")
            entries[-1][m.group(1)] = value
            continue
        fail(
            f,
            n,
            "unsupported requirements syntax; use the block format for Git-pinned dependencies",
        )

    covered = []
    for manager in config.get("customManagers", []):
        if manager.get("customType") != "regex" or manager.get("depTypeTemplate") != "ansible-git":
            continue
        if not any(
            fnmatch_renovate(p, f) for p in manager.get("managerFilePatterns", [])
        ):
            continue
        for pattern in manager.get("matchStrings", []):
            py = re.sub(r"\(\?<([A-Za-z]\w*)>", r"(?P<\1>", pattern)
            for m in re.finditer(py, text):
                covered.append(
                    (m, text[: m.start()].count("\n") + 1, text[: m.end()].count("\n") + 1)
                )

    managers = config.get("enabledManagers")
    if managers is not None and "custom.regex" not in managers:
        fail(f, 1, "Renovate custom.regex manager is disabled")

    galaxy = config.get("ansible-galaxy") or {}
    if galaxy.get("enabled", True):
        fail(f, 1, "Renovate ansible-galaxy manager must stay disabled")

    for e in entries:
        n = e["line"]
        if e["section"] == "collections":
            source = e.get("name", "")
            kind = e.get("type")
            field_ok = kind == "git"
        else:
            source = e.get("src", "")
            field_ok = e.get("scm", "git") == "git" and "src" in e
        version = e.get("version", "")
        m = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)\.git", source)
        if not field_ok or not m:
            fail(f, n, "dependency must come directly from an upstream GitHub repository")
        if not re.fullmatch(r"[a-f0-9]{40}", version):
            fail(f, n, "dependency must be pinned to a full 40-character commit SHA")
        hits = [
            x
            for x, start, end in covered
            if start <= n <= end and x.groupdict().get("currentDigest") == version
        ]
        if len(hits) != 1 or (m and hits[0].groupdict().get("depName") != m.group(1)):
            fail(f, n, "Renovate must match this dependency exactly once")


for f in sorted(requirements):
    check_requirements(f)


def scalar(s):
    s = re.split(r"\s+#", s.strip(), maxsplit=1)[0].strip().rstrip(",")
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
    return s


keypat = re.compile(
    r"""^\s*(?:-\s+)?(?:image|image\.params\.image|[A-Za-z0-9_]*_image)\s*[:=]\s*(.*)$"""
)
variables = {}


def declarations(text):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:-\s+)?([A-Za-z0-9_]+|[A-Za-z0-9_.]+)\s*[:=]\s*(.*)$", line)
        if not m:
            continue
        value = m.group(2).strip()
        if value in (">", ">-", "|", "|-"):
            value = next((x.strip() for x in lines[i + 1 :] if x.strip()), "")
        yield i + 1, line, m.group(1), scalar(value)


for f, t in texts.items():
    if f.endswith((".yml", ".yaml", ".j2", ".toml")):
        for n, line, key, value in declarations(t):
            variables.setdefault(key, []).append(value)

DIGEST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$")


def image_ok(value, depth=0):
    if DIGEST.fullmatch(value):
        return True
    if depth > 5:
        return False
    m = re.fullmatch(r"(.*?)\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}(.*)", value)
    if not m:
        return False
    vals = variables.get(m.group(2), [])
    return bool(vals) and all(
        image_ok(m.group(1) + v + m.group(3), depth + 1) for v in vals
    )


for f, text in texts.items():
    if f.endswith(".md"):
        continue
    base = os.path.basename(f)
    if f.startswith(".github/workflows/") or base in ("action.yml", "action.yaml"):
        for n, line in enumerate(text.splitlines(), 1):
            m = re.match(r"^\s*-?\s*uses:\s*(.+)", line)
            if m:
                value = scalar(m.group(1))
                if value.startswith("./"):
                    continue
                if value.startswith("docker://"):
                    if not image_ok(value[len("docker://") :]):
                        fail(f, n, f"container action is not digest pinned: {value}")
                elif not re.fullmatch(r"[\w.-]+/[\w./-]+@[a-f0-9]{40}", value):
                    fail(f, n, f"GitHub Action is not pinned to a commit SHA: {value}")

    if base.startswith(("Dockerfile", "Containerfile")) or base.endswith(
        (".Dockerfile", ".dockerfile")
    ):
        stages = {"scratch"}
        for n, line in enumerate(text.splitlines(), 1):
            m = re.match(
                r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.I
            )
            if m:
                image, alias = m.groups()
                if image.lower() not in stages and not DIGEST.fullmatch(image):
                    fail(f, n, f"base image is not digest pinned: {image}")
                if alias:
                    stages.add(alias.lower())

    if f.endswith((".yml", ".yaml", ".j2", ".toml")):
        for n, line, key, value in declarations(text):
            if not keypat.match(line) or not value:
                continue
            if value.lower() in ("true", "false"):
                continue
            if not image_ok(value):
                fail(f, n, f"container image is not digest pinned: {value}")

for workflow_path, workflow_text in texts.items():
    if workflow_path.startswith(".github/workflows/") and workflow_path.endswith((".yml", ".yaml")):
        for problem in check_workflow(workflow_text):
            fail(workflow_path, 1, problem)

if errors:
    print("\n".join(errors), file=sys.stderr)
    sys.exit(1)
print("Supply-chain pinning checks passed.")
