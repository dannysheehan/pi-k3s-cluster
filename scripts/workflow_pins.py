"""Validate the resolved structure of GitHub Actions workflows."""
import re

import yaml


IMAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}")
ACTION = re.compile(r"[\w.-]+/[\w./-]+@[a-f0-9]{40}")


def pinned_image(container):
    if isinstance(container, dict):
        container = container.get("image")
    return isinstance(container, str) and bool(IMAGE.fullmatch(container))


def check_workflow(text):
    workflow = yaml.safe_load(text)
    for name, job in workflow["jobs"].items():
        if "container" in job and not pinned_image(job["container"]):
            yield f"jobs.{name}.container needs a literal sha256 image digest"
        for service, spec in job.get("services", {}).items():
            if not pinned_image(spec):
                yield f"jobs.{name}.services.{service} needs a literal sha256 image digest"
        for step in [job, *job.get("steps", [])]:
            if "uses" not in step:
                continue
            ref = step["uses"]
            if ref.partition("@")[0].lower() == "actions/checkout":
                inputs = step.get("with") or {}
                if not isinstance(inputs, dict) or inputs.get("persist-credentials") is not False:
                    yield f"jobs.{name} requires actions/checkout with persist-credentials: false"
            if ref.startswith("docker://"):
                if not pinned_image(ref[len("docker://"):]):
                    yield f"jobs.{name} uses a container action without a digest"
            elif not ref.startswith("./") and not ACTION.fullmatch(ref):
                yield f"jobs.{name} needs a full commit SHA for external actions"
