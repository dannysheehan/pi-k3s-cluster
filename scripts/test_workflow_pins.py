"""Offline regression tests for workflow pins and checkout credentials."""
import unittest

from workflow_pins import check_workflow


def check_ci(text):
    return check_workflow("permissions: {contents: read}\n" + text)


class WorkflowPins(unittest.TestCase):
    def test_permissions(self):
        job = "jobs: {build: {steps: []}}"
        for prefix in ("", "permissions: write-all", "permissions: read-all",
                       "permissions: {contents: read, id-token: write}"):
            with self.subTest(prefix=prefix):
                self.assertTrue(list(check_workflow(prefix + "\n" + job)))
        for value in ("write-all", "{contents: write}", "{packages: read}"):
            with self.subTest(value=value):
                self.assertTrue(list(check_ci("jobs: {build: {permissions: " + value + "}}")))
        self.assertEqual(list(check_ci("jobs: {build: {permissions: {}}}")), [])

    def test_pins(self):
        image = "node:22@sha256:" + "a" * 64
        for job in (
            "container: IMAGE",
            "container: {image: 'IMAGE'}",
            "services: {db: {image: IMAGE}}",
            "steps: [{uses: 'docker://IMAGE'}]",
        ):
            with self.subTest(job=job):
                template = "jobs:\n  build:\n    " + job
                for ref in ("node:22", "node@sha256:abc"):
                    self.assertTrue(list(check_ci(template.replace("IMAGE", ref))))
                self.assertEqual(list(check_ci(template.replace("IMAGE", image))), [])

    def test_actions(self):
        template = "jobs: {build: {steps: [{uses: 'REF'}]}}"
        for ref in ("./local", "actions/setup-python@" + "a" * 40):
            self.assertEqual(list(check_ci(template.replace("REF", ref))), [])
        self.assertTrue(list(check_ci(template.replace("REF", "actions/setup-python@v5"))))

    def test_checkout_credentials(self):
        ref = "actions/checkout@" + "a" * 40
        step = "jobs:\n  build:\n    steps:\n      - uses: " + ref
        setting = "\n        with:\n          persist-credentials: "
        for suffix in ("", setting + "true", setting + "0", setting + "${{ inputs.persist }}"):
            with self.subTest(suffix=suffix):
                errors = list(check_ci(step + suffix))
                self.assertEqual(len(errors), 1)
                self.assertIn("persist-credentials", errors[0])
        self.assertEqual(list(check_ci(step + setting + "false")), [])


if __name__ == "__main__":
    unittest.main()
