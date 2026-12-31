"""Reject version-only changes to checksum-pinned downloads on pull requests."""
import os
from pathlib import Path
import re
import subprocess


def read(path, revision):
    if revision:
        if not re.fullmatch("[0-9a-f]{40}", revision):
            raise ValueError("Expected a full base commit SHA")
        return subprocess.check_output(["git", "show", f"{revision}:{path}"], text=True)
    return Path(path).read_text()


def assets(revision):
    # Only read public version and checksum fields. Other fields can be vaulted.
    text = read("group_vars/all.yml", revision)
    for name in ("gateway_api", "multus", "whereabouts", "flux"):
        version = re.search(rf'(?m)^{name}_version: "([^"]+)"', text)
        pins = re.findall(rf"(?m)^{name}\w*_manifest_checksum: >-\n  sha256:([a-f0-9]{{64}})$", text)
        if not revision and (not version or not pins):
            raise SystemExit(f"{name}: missing version or manifest checksums")
        if not revision and name == "multus":
            tag = version[1]
            image = f"ghcr.io/k8snetworkplumbingwg/multus-cni:{tag}-thick@sha256:"
            patch = f"files/patches/multus-daemonset-thick-{tag}.yml.j2"
            if not re.search(r"(?m)^multus_image: >-\n  " + re.escape(image) + r"[a-f0-9]{64}$", text):
                raise SystemExit("Multus requires a matching digest-pinned thick image")
            if not Path(patch).is_file() or patch not in Path("03-addons.yml").read_text():
                raise SystemExit("Review and reference the Multus patch for this release")
        if version and pins:
            yield name, version[1], sorted(pins)


base = os.environ.get("PR_BASE_SHA")
previous = {key: (version, digest) for key, version, digest in assets(base)} if base else {}
for key, version, digest in assets(None):
    if key in previous:
        old_version, old_digest = previous[key]
        if version != old_version and digest == old_digest:
            raise SystemExit(f"{key}: update the reviewed checksums with the release version")
