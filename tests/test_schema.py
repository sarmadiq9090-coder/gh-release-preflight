import importlib.util
import json
import unittest
from pathlib import Path

import gh_release_batch as batch
import gh_release_preflight as preflight
from tests.test_batch import RepositoryAPI, entry

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Optional schema test dependency is absent")
class SchemaTests(unittest.TestCase):
    def test_every_report_shape(self):
        from jsonschema import Draft202012Validator
        single = json.loads((ROOT / "report.schema.json").read_text(encoding="utf-8"))
        multi = json.loads((ROOT / "batch.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(single)
        Draft202012Validator.check_schema(multi)
        validator = Draft202012Validator(single)
        validator.validate(preflight.inspect("example/healthy", RepositoryAPI()))
        validator.validate(batch.error_report("An example inspection error."))
        for full in (False, True):
            report = batch.inspect_many([entry("example/healthy"), entry("example/warning"),
                                         entry("example/failing"), entry("example/inaccessible")],
                                         full=full, make_api=RepositoryAPI)
            Draft202012Validator(multi).validate(report)
            if full:
                for item in report["repositories"]:
                    if "report" in item:
                        validator.validate(item["report"])
        Draft202012Validator(multi).validate(batch.error_report("Invalid input."))


if __name__ == "__main__":
    unittest.main()
