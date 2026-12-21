#!/usr/bin/env python3
"""Unit tests for scripts/usage_audit.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT_PATH = SKILL_DIR / "scripts" / "usage_audit.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import usage_audit  # noqa: E402


def make_report(
    name: str,
    *,
    body_lines: int = 120,
    est_body_tokens: int = 1200,
    has_triggers: bool = True,
    has_behavioral: bool = True,
) -> dict:
    return {
        "skill_name": name,
        "score": 100.0,
        "grade": "A",
        "passed": True,
        "metrics": {
            "body_lines": body_lines,
            "est_body_tokens": est_body_tokens,
            "has_triggers_eval": has_triggers,
            "has_behavioral_eval": has_behavioral,
        },
    }


class TestUsageAudit(unittest.TestCase):
    FIXED_NOW = datetime(2026, 12, 18, 0, 0, 0, tzinfo=timezone.utc)

    def test_slim_down_detection_lines_and_tokens(self) -> None:
        gate = {
            "reports": [
                make_report("healthy-skill", body_lines=150, est_body_tokens=1800),
                make_report("long-lines-skill", body_lines=620, est_body_tokens=3200),
                make_report("dense-tokens-skill", body_lines=380, est_body_tokens=5600),
            ],
            "collisions": [],
        }
        res = usage_audit.audit_catalog(gate, None, max_lines=500, max_tokens=5000, now=self.FIXED_NOW)
        slim_names = [item["skill_name"] for item in res["buckets"]["slim_down"]]
        self.assertEqual(slim_names, ["long-lines-skill", "dense-tokens-skill"])
        self.assertEqual(res["summary"]["slim_down_count"], 2)
        self.assertIn("body_lines=620 > 500", res["buckets"]["slim_down"][0]["reasons"])
        self.assertIn("est_body_tokens=5600 > 5000", res["buckets"]["slim_down"][1]["reasons"])

    def test_collision_bucket_merge_and_disambiguate(self) -> None:
        gate = {
            "reports": [
                make_report("alpha-skill"),
                make_report("beta-skill"),
                make_report("gamma-skill"),
                make_report("delta-skill"),
            ],
            "collisions": [
                {
                    "skill_a": "alpha-skill",
                    "skill_b": "beta-skill",
                    "similarity": 0.82,
                    "severity": "ERROR",
                },
                {
                    "skill_a": "gamma-skill",
                    "skill_b": "delta-skill",
                    "similarity": 0.61,
                    "severity": "WARN",
                },
            ],
        }
        res = usage_audit.audit_catalog(gate, None, now=self.FIXED_NOW)
        bucket = {item["skill_name"]: item for item in res["buckets"]["merge_or_disambiguate"]}
        self.assertEqual(set(bucket.keys()), {"alpha-skill", "beta-skill", "gamma-skill", "delta-skill"})
        self.assertEqual(bucket["alpha-skill"]["recommended_action"], "merge_candidate")
        self.assertEqual(bucket["gamma-skill"]["recommended_action"], "disambiguate_description")
        self.assertEqual(bucket["alpha-skill"]["route_to"], "skill-author")

    def test_zombie_detection_zero_use_and_stale_days(self) -> None:
        gate = {
            "reports": [
                make_report("active-recent"),
                make_report("never-used"),
                make_report("stale-skill"),
                make_report("already-archived"),
            ],
            "collisions": [],
        }
        usage = {
            "active-recent": {
                "use_count": 12,
                "last_used_at": "2026-12-01T10:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "never-used": {
                "use_count": 0,
                "last_used_at": None,
                "state": "active",
                "pinned": False,
            },
            "stale-skill": {
                "use_count": 4,
                "last_used_at": "2026-09-01T10:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "already-archived": {
                "use_count": 0,
                "last_used_at": None,
                "state": "archived",
                "pinned": False,
            },
        }
        res = usage_audit.audit_catalog(gate, usage, stale_days=60, now=self.FIXED_NOW)
        zombies = {item["skill_name"]: item for item in res["buckets"]["zombie_or_deprecate"]}
        self.assertEqual(set(zombies.keys()), {"never-used", "stale-skill"})
        self.assertIn("use_count == 0", zombies["never-used"]["reason"])
        self.assertGreater(zombies["stale-skill"]["age_days"], 60)
        self.assertEqual(res["summary"]["archived_skipped"], 1)

    def test_pinned_exempts_from_zombie(self) -> None:
        gate = {
            "reports": [
                make_report("pinned-zero-use"),
                make_report("pinned-stale"),
                make_report("unpinned-stale"),
            ],
            "collisions": [],
        }
        usage = {
            "pinned-zero-use": {
                "use_count": 0,
                "last_used_at": None,
                "state": "active",
                "pinned": True,
            },
            "pinned-stale": {
                "use_count": 3,
                "last_used_at": "2026-01-15T00:00:00+00:00",
                "state": "active",
                "pinned": True,
            },
            "unpinned-stale": {
                "use_count": 3,
                "last_used_at": "2026-01-15T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
        }
        res = usage_audit.audit_catalog(gate, usage, stale_days=60, now=self.FIXED_NOW)
        zombie_names = [item["skill_name"] for item in res["buckets"]["zombie_or_deprecate"]]
        exempt_names = [item["skill_name"] for item in res["exempt_pinned"]]
        self.assertEqual(zombie_names, ["unpinned-stale"])
        self.assertEqual(exempt_names, ["pinned-zero-use", "pinned-stale"])
        self.assertEqual(res["summary"]["pinned_exempt"], 2)

    def test_grace_window_exempts_newly_authored_skill(self) -> None:
        gate = {
            "reports": [
                make_report("brand-new-skill"),
                make_report("old-unused-skill"),
            ],
            "collisions": [],
        }
        usage = {
            "brand-new-skill": {
                "use_count": 0,
                "last_used_at": None,
                "created_at": "2026-12-10T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "old-unused-skill": {
                "use_count": 0,
                "last_used_at": None,
                "created_at": "2026-10-01T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
        }
        res = usage_audit.audit_catalog(gate, usage, stale_days=60, grace_days=14, now=self.FIXED_NOW)
        self.assertEqual([i["skill_name"] for i in res["exempt_grace"]], ["brand-new-skill"])
        self.assertEqual([i["skill_name"] for i in res["buckets"]["zombie_or_deprecate"]], ["old-unused-skill"])
        self.assertEqual(res["summary"]["grace_exempt"], 1)

    def test_missing_eval_debt_detection(self) -> None:
        gate = {
            "reports": [
                make_report("high-use-no-evals", has_triggers=False, has_behavioral=False),
                make_report("active-no-behavioral", has_triggers=True, has_behavioral=False),
                make_report("complete-skill", has_triggers=True, has_behavioral=True),
                make_report("zombie-no-evals", has_triggers=False, has_behavioral=False),
            ],
            "collisions": [],
        }
        usage = {
            "high-use-no-evals": {
                "use_count": 15,
                "last_used_at": "2026-12-10T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "active-no-behavioral": {
                "use_count": 2,
                "last_used_at": "2026-12-12T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "complete-skill": {
                "use_count": 20,
                "last_used_at": "2026-12-15T00:00:00+00:00",
                "state": "active",
                "pinned": False,
            },
            "zombie-no-evals": {
                "use_count": 0,
                "last_used_at": None,
                "state": "active",
                "pinned": False,
            },
        }
        res = usage_audit.audit_catalog(gate, usage, stale_days=60, min_eval_uses=5, now=self.FIXED_NOW)
        debt = {item["skill_name"]: item for item in res["buckets"]["missing_eval_debt"]}
        self.assertEqual(set(debt.keys()), {"high-use-no-evals", "active-no-behavioral"})
        self.assertEqual(debt["high-use-no-evals"]["priority"], "high")
        self.assertEqual(
            debt["high-use-no-evals"]["missing"],
            ["evals/triggers.json", "evals/evals.json"],
        )
        self.assertEqual(debt["active-no-behavioral"]["priority"], "medium")
        self.assertEqual(debt["active-no-behavioral"]["missing"], ["evals/evals.json"])

    def test_check_report_pass_and_fail(self) -> None:
        gate = {
            "reports": [
                make_report("bloated-skill", body_lines=540, est_body_tokens=5100, has_triggers=False),
            ],
            "collisions": [],
        }
        res = usage_audit.audit_catalog(gate, None, now=self.FIXED_NOW)
        md_report = usage_audit.format_markdown(res)

        ok, errs = usage_audit.check_report_text(md_report)
        self.assertTrue(ok, f"Expected valid report, got errors: {errs}")

        # Missing buckets and metrics must fail
        bad_report = "You should review your skills occasionally and trim long markdown files."
        ok_bad, errs_bad = usage_audit.check_report_text(bad_report)
        self.assertFalse(ok_bad)
        self.assertGreaterEqual(len(errs_bad), 2)

        # CLI subprocess test for --check-report and --expect-no-audit
        proc_ok = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--check-report"],
            input=md_report,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)

        proc_nontarget = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--check-report", "--expect-no-audit"],
            input="该问题属于单点新 Skill 立项评估，请交由 skill-triage 评估 ROI，无需运行仓库体检。",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc_nontarget.returncode, 0, proc_nontarget.stderr)

    def test_check_report_reuses_now_for_expected_counts(self) -> None:
        stamp = "2026-12-18T00:00:00+00:00"
        stale_usage = {"zombie-skill": {"use_count": 0, "last_used_at": "2026-01-01T00:00:00+00:00"}}
        gate = {
            "reports": [make_report("zombie-skill"), make_report("bloated-skill", body_lines=540, est_body_tokens=5100)],
            "collisions": [],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            gate_path = tmp / "gate.json"
            usage_path = tmp / "usage.json"
            gate_path.write_text(json.dumps(gate), encoding="utf-8")
            usage_path.write_text(json.dumps(stale_usage), encoding="utf-8")

            produced = subprocess.run(
                [
                    sys.executable, str(SCRIPT_PATH),
                    "--gate-json", str(gate_path), "--usage-file", str(usage_path), "--now", stamp,
                ],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(produced.returncode, 0, produced.stderr)

            checked = subprocess.run(
                [
                    sys.executable, str(SCRIPT_PATH), "--check-report",
                    "--gate-json", str(gate_path), "--usage-file", str(usage_path), "--now", stamp,
                ],
                input=produced.stdout,
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_cli_atomic_output_and_symlink_rejection(self) -> None:
        gate = {"reports": [make_report("demo-skill")], "collisions": []}
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            gate_path = tmp / "gate.json"
            gate_path.write_text(json.dumps(gate), encoding="utf-8")
            out_path = tmp / "report.json"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--gate-json",
                    str(gate_path),
                    "--format",
                    "json",
                    "--output",
                    str(out_path),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            parsed = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["summary"]["total_skills"], 1)

            # Verify atomic_write_text respects process umask (not forced 0o600)
            import os, stat
            old_umask = os.umask(0o022)
            try:
                umask_out = tmp / "umask.md"
                usage_audit.atomic_write_text(umask_out, "ok\n")
                self.assertEqual(stat.S_IMODE(umask_out.stat().st_mode), 0o644)
            finally:
                os.umask(old_umask)

            # Symlink destination must be rejected
            target_file = tmp / "real.txt"
            target_file.write_text("protected", encoding="utf-8")
            link_path = tmp / "link.json"
            link_path.symlink_to(target_file)

            proc_sym = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--gate-json",
                    str(gate_path),
                    "--output",
                    str(link_path),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(proc_sym.returncode, 0)
            self.assertEqual(target_file.read_text(encoding="utf-8"), "protected")


if __name__ == "__main__":
    unittest.main()
