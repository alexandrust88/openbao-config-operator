"""Require every named step once per scenario, allowing extra Chainsaw cleanup cases."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

expected = Counter()
root = Path(sys.argv[2]) if len(sys.argv) > 2 else Path('test/kind')
for path in sorted(root.rglob('chainsaw-test.yaml')):
    test = json.loads(subprocess.check_output(['yq', '--yaml-fix-merge-anchor-to-spec', '-o=json', '.', path]))
    spec = test['spec']
    for step in spec['steps']:
        expected[test['metadata']['name'], step['name']] += len(spec.get('scenarios') or [None])

actual = Counter()
report = ET.parse(sys.argv[1])
failed = []
for suite in report.iter('testsuite'):
    for case in suite.findall('testcase'):
        key = suite.attrib['name'], case.attrib['name']
        if any(case.find(tag) is not None for tag in ('skipped', 'failure', 'error')):
            failed.append(key)
        if key[1] != '@cleanup' and not key[1].startswith('cleanup ('):
            actual[key] += 1
# Assertions and client failures may contain provider payloads. Publish only test metadata.
if len(sys.argv) > 3:
    for node in report.iter():
        node.text = node.tail = None
        node.attrib = {k: v for k, v in node.attrib.items()
                       if k in ('name', 'time', 'tests', 'failures', 'errors', 'skipped')}
        for child in list(node):
            if child.tag not in ('testsuite', 'testcase', 'failure', 'error', 'skipped'):
                node.remove(child)
    report.write(sys.argv[3], encoding='utf-8', xml_declaration=True)
if failed:
    sys.exit(f'unsuccessful Chainsaw cases: {failed}')
if not expected or expected != actual:
    sys.exit(f'Chainsaw steps missing: {expected - actual}, unexpected: {actual - expected}')
print(f'Verified {sum(expected.values())} Chainsaw steps including scenario repetitions')
