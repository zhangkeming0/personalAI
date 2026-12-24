#!/usr/bin/env python3
"""Unit tests for skills/skill-retro/scripts/decision_log.py."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import decision_log  # noqa: E402


class TestDecisionLog(unittest.TestCase):
    def test_record_query_and_verify_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "demo-skill"
            (sdir / "evals").mkdir(parents=True)

            rec1 = decision_log.record_decision(
                sdir / "evals" / "decisions.jsonl",
                skill_name="demo-skill",
                root_cause="trigger",
                diagnosis="Missed Chinese latency debugging prompt",
                revision="Added broad 'debug' keyword alone",
                evidence="route-eval caused 3 false positives (F1=0.71)",
                outcome="reject",
                ts_iso="2026-12-24T10:00:00Z",
            )
            self.assertEqual(rec1["id"], "DEC-2026-12-24-001")

            rec2 = decision_log.record_decision(
                sdir / "evals" / "decisions.jsonl",
                skill_name="demo-skill",
                root_cause="trigger",
                diagnosis="Missed Chinese latency debugging prompt",
                revision="Added bilingual latency/postmortem cues + explicit negative boundary",
                evidence="route-eval F1=1.000, repo collision max=0.22",
                outcome="accept",
                rejected_alternatives=["Merging into prompt-backfill"],
                regression_ref="evals/triggers.json",
                ts_iso="2026-12-24T10:30:00Z",
            )
            self.assertEqual(rec2["id"], "DEC-2026-12-24-002")

            # Verify CLI exits 0
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = decision_log.main(["verify", "--skill-dir", str(sdir), "--json"])
            self.assertEqual(rc, 0)
            vdata = json.loads(buf.getvalue())
            self.assertEqual(vdata["records"], 2)

            # Query surfaces rejected items first in Markdown
            qbuf = io.StringIO()
            with redirect_stdout(qbuf):
                qrc = decision_log.main(["query", "--skill-dir", str(sdir)])
            self.assertEqual(qrc, 0)
            md = qbuf.getvalue()
            self.assertIn("Rejected Alternatives (Do NOT Repeat)", md)
            self.assertIn("Added broad 'debug' keyword alone", md)
            self.assertIn("Merging into prompt-backfill", md)
            self.assertLess(md.index("Rejected Alternatives"), md.index("Recent Decisions"))

    def test_overlay_merge_and_graceful_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "demo-skill"
            (sdir / "evals").mkdir(parents=True)
            overlay_root = root / "private-overlays"
            (overlay_root / "demo-skill").mkdir(parents=True)

            decision_log.record_decision(
                overlay_root / "demo-skill" / "decisions.jsonl",
                skill_name="demo-skill",
                root_cause="overlay",
                diagnosis="Internal workflow required custom flag",
                revision="Added private overlay hint",
                evidence="Internal replay passed 3/3",
                outcome="accept",
                ts_iso="2026-12-24T11:00:00Z",
            )

            old_env = os.environ.get("SKILL_OVERLAY_DIR")
            try:
                os.environ["SKILL_OVERLAY_DIR"] = str(overlay_root)
                payload = decision_log.query_decisions(
                    sdir / "evals" / "decisions.jsonl",
                    skill_name="demo-skill",
                    include_overlay=True,
                )
                self.assertEqual(payload["total_records"], 1)
                self.assertEqual(payload["decisions"][0]["_source"], "overlay")

                # Unset overlay degrades gracefully with 0 records
                os.environ.pop("SKILL_OVERLAY_DIR", None)
                payload_no_ov = decision_log.query_decisions(
                    sdir / "evals" / "decisions.jsonl",
                    skill_name="demo-skill",
                    include_overlay=True,
                )
                self.assertEqual(payload_no_ov["total_records"], 0)
            finally:
                if old_env is not None:
                    os.environ["SKILL_OVERLAY_DIR"] = old_env
                else:
                    os.environ.pop("SKILL_OVERLAY_DIR", None)

    def test_rejects_duplicate_id_and_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "decisions.jsonl"
            decision_log.record_decision(
                ledger,
                skill_name="demo-skill",
                root_cause="script",
                diagnosis="d1",
                revision="r1",
                evidence="e1",
                outcome="accept",
                decision_id="DEC-FIXED-001",
            )
            with self.assertRaises(ValueError):
                decision_log.record_decision(
                    ledger,
                    skill_name="demo-skill",
                    root_cause="script",
                    diagnosis="d2",
                    revision="r2",
                    evidence="e2",
                    outcome="reject",
                    decision_id="DEC-FIXED-001",
                )

            # Symlink target must be rejected
            outside = root / "outside.jsonl"
            outside.write_text("", encoding="utf-8")
            sym_ledger = root / "sym_decisions.jsonl"
            sym_ledger.symlink_to(outside)
            with self.assertRaises(ValueError):
                decision_log.record_decision(
                    sym_ledger,
                    skill_name="demo-skill",
                    root_cause="script",
                    diagnosis="d3",
                    revision="r3",
                    evidence="e3",
                    outcome="defer",
                )

    def test_verify_detects_corrupt_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "decisions.jsonl"
            ledger.write_text('{"id":"X1","diagnosis":"a","revision":"b","evidence":"c","outcome":"bogus"}\n', encoding="utf-8")
            recs, errs = decision_log.load_ledger(ledger)
            self.assertEqual(len(recs), 0)
            self.assertTrue(any("invalid outcome" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
