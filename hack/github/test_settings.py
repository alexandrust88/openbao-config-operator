"""Exercise the settings script with a local gh stand-in. Never contact GitHub."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("apply-settings.sh")
GH = r"""#!/usr/bin/env bash
set -eu
[[ $1 == api ]] || exit 2
shift 3
if [[ $1 == -X ]]; then
  if [[ $CASE == limited && $3 == */environments/* ]]; then exit 4; fi
  # Consume piped requests like gh, even when the response ignores the body.
  if [[ ${4:-} == --input && ${5:-} == - ]]; then
    if [[ $3 == repos/example/project/rulesets/1 ]]; then cat > "$OUTPUT"; else cat >/dev/null; fi
  fi
  if [[ $3 == repos/example/project/environments/release && $CASE == refused ]]; then
    echo "upgrade to github pro" >&2
    exit 1
  fi
  exit 0
fi
case "$1" in
  user) echo free ;;
  repos/example/project) [[ $CASE == limited ]] && echo true || echo false ;;
  users/example) echo 12 ;;
  repos/example/project/rulesets)
    if [[ $# == 1 ]]; then echo '[]'; elif [[ $3 == *'"main"'* ]]; then echo 1; fi ;;
  repos/example/project/rulesets/1)
    echo '{"rules":[{"type":"code_scanning","parameters":{"code_scanning_tools":[{"tool":"Scorecard","alerts_threshold":"errors","security_alerts_threshold":"high_or_higher"},{"tool":"zizmor","alerts_threshold":"errors","security_alerts_threshold":"high_or_higher"}]}}]}' ;;
  */deployment-branch-policies)
    if [[ $3 == .total_count ]]; then
      if [[ $CASE == extra && $1 == */release/* ]]; then echo 2
      elif [[ $1 == */release-please/* ]]; then echo 2
      else echo 1; fi
    fi ;;
  */environments/*) echo true ;;
  --paginate|*/pages) ;;
  *) exit 3 ;;
esac
"""


class Settings(unittest.TestCase):
    def apply(self, case):
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp, "gh")
            gh.write_text(GH)
            gh.chmod(0o700)
            output = Path(tmp, "rules.json")
            env = {"PATH": tmp + os.pathsep + os.environ["PATH"], "OUTPUT": str(output), "CASE": case}
            result = subprocess.run(["bash", SCRIPT, "example/project"], env=env, text=True, capture_output=True)
            return result, json.loads(output.read_text()) if output.exists() else None

    def test_scanning_tools_survive_reapply(self):
        result, body = self.apply("normal")
        self.assertEqual(result.returncode, 0, result.stderr)
        rule = next(rule for rule in body["rules"] if rule["type"] == "code_scanning")
        self.assertEqual({tool["tool"] for tool in rule["parameters"]["code_scanning_tools"]},
                         {"CodeQL", "Scorecard", "zizmor"})

    def test_skip_environments_without_protection(self):
        result, _ = self.apply("limited")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("protected deployment environments", result.stderr)

    def test_reject_unprotected_deployments(self):
        for case, reason in (("refused", "upgrade to github pro"), ("extra", "unexpected deployment refs")):
            with self.subTest(case=case):
                result, _ = self.apply(case)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(reason, result.stderr)
