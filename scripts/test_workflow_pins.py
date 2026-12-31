"""Offline regression tests for both supported job container forms."""
import unittest

from workflow_pins import check_workflow


class WorkflowPins(unittest.TestCase):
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
                    self.assertTrue(list(check_workflow(template.replace("IMAGE", ref))))
                self.assertEqual(list(check_workflow(template.replace("IMAGE", image))), [])

    def test_actions(self):
        template = "jobs: {build: {steps: [{uses: 'REF'}]}}"
        for ref in ("./local", "actions/checkout@" + "a" * 40):
            self.assertEqual(list(check_workflow(template.replace("REF", ref))), [])
        self.assertTrue(list(check_workflow(template.replace("REF", "actions/checkout@v7"))))


if __name__ == "__main__":
    unittest.main()
