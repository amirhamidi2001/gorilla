"""Static guards for the architecture rules (cheap source scans)."""

import re
from pathlib import Path

from django.test import SimpleTestCase

import plans

PLANS_DIR = Path(plans.__file__).resolve().parent
PROJECT_DIR = PLANS_DIR.parent


def source_files(*roots, exclude=("tests", "migrations")):
    for root in roots:
        for path in Path(root).rglob("*.py"):
            if any(part in exclude for part in path.parts):
                continue
            yield path


class StatusDisciplineTests(SimpleTestCase):
    ASSIGN = re.compile(r"\b(req|request|locked|plan_request|stale)\.status\s*=(?!=)")
    BULK = re.compile(r"\.update\([^)]*\bstatus\s*=")

    def test_request_status_is_only_written_by_the_state_machine(self):
        allowed = {PLANS_DIR / "services" / "state_machine.py"}
        offenders = []
        for path in source_files(PLANS_DIR, PROJECT_DIR / "admin_panel"):
            if path in allowed:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip().startswith("#"):
                    continue
                if self.ASSIGN.search(line):
                    offenders.append(f"{path.relative_to(PROJECT_DIR)}:{number}: {line.strip()}")
        self.assertEqual(offenders, [])

    def test_no_bulk_status_updates_outside_tests(self):
        offenders = []
        for path in source_files(PLANS_DIR, PROJECT_DIR / "admin_panel"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if self.BULK.search(line):
                    offenders.append(f"{path.relative_to(PROJECT_DIR)}:{number}")
        self.assertEqual(offenders, [])

    def test_only_the_state_machine_opens_the_status_window(self):
        users = [
            p.name for p in source_files(PLANS_DIR, PROJECT_DIR / "admin_panel")
            if "status_change_allowed()" in p.read_text(encoding="utf-8")
            and p.name not in {"state_machine.py", "requests.py"}  # requests.py = the definition
        ]
        self.assertEqual(users, [])


class LayeringTests(SimpleTestCase):
    def test_plans_does_not_import_admin_panel_outside_template_tags(self):
        offenders = []
        for path in source_files(PLANS_DIR):
            if path.parent.name == "templatetags":
                continue
            text = path.read_text(encoding="utf-8")
            if re.search(r"^\s*(from|import)\s+admin_panel\b", text, re.MULTILINE):
                offenders.append(path.name)
        self.assertEqual(offenders, [])

    def test_plans_services_do_not_log_admin_actions(self):
        for path in source_files(PLANS_DIR):
            self.assertNotIn("log_admin_action", path.read_text(encoding="utf-8"), path.name)
