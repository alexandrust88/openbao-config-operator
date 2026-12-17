"""Generated API navigation, compatibility anchors and per-kind page contracts."""
import hashlib
import re
import unittest

import yaml

import apiref
import examplesref


class ReferencePagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.crds = apiref.load_crds(apiref.ROOT / 'config/crd/bases')
        cls.pages = apiref.render(apiref.ROOT / 'config/crd/bases')

    def test_every_kind_has_unique_page_and_metadata(self):
        targets = set()
        for crd in self.crds:
            kind = crd['spec']['names']['kind']
            target = 'reference/api/' + apiref.kind_filename(crd)
            self.assertNotIn(target, targets)
            targets.add(target)
            page = self.pages[target]
            metadata = yaml.safe_load(page.split('---', 2)[1])
            self.assertEqual(metadata['title'], kind + ' CRD reference')
            self.assertIn(kind, metadata['description'])
            self.assertIn('\n# ' + kind + '\n', page)
            self.assertIn('\n## Fields\n', page)
            self.assertIn('## Example', page)
            self.assertIn('### Spec', page)
            self.assertIn('### Status', page)
            self.assertTrue(page.split('---', 2)[2].lstrip().startswith('# ' + kind + '\n'))
            self.assertNotIn('Example:', page.split('## Example')[0])
            self.assertIn('](' + apiref.kind_filename(crd) + ')', self.pages['reference/api/index.md'])
        self.assertEqual(sum(path.endswith('.md') for path in self.pages), len(self.crds) + 7)

    def test_index_and_installed_schema_lookup_cover_every_kind(self):
        index = self.pages['reference/api/index.md']
        self.assertIn('class="api-directory"', index)
        for crd in self.crds:
            spec = crd['spec']
            page = self.pages['reference/api/' + apiref.kind_filename(crd)]
            for version in spec['versions']:
                if version['served']:
                    command = (f"kubectl explain {spec['names']['plural']}.spec "
                               f"--api-version={spec['group']}/{version['name']} --recursive")
                    self.assertIn(command, page)
            self.assertIn('class="api-required"', page)
            self.assertIn('](#spec)', page)
            self.assertIn('](#status)', page)

    def test_conditional_fields_and_cel_are_readable_without_script(self):
        page = self.pages['reference/api/auth-jwtauthconfig.md']
        field = page.split('id="field-spec-oidcClientSecretSecretRef-key"', 1)[1].split('</tr>', 1)[0]
        self.assertIn('Required in <code>spec.oidcClientSecretSecretRef</code>', field)
        self.assertIn('<summary>CEL expression</summary>', page)
        self.assertIn('set exactly one of oidcDiscoveryURL', page)
        for row in re.findall(r'<tr><td>.*?</tr>', page):
            self.assertNotIn('<td></td>', row)

    def test_validation_retains_escaped_expression_and_field_path(self):
        rule = {'rule': 'self.size() < 5', 'message': 'use <5', 'fieldPath': '.items'}
        rendered, = apiref.cel_rules({'x-kubernetes-validations': [rule]})
        self.assertIn('use &lt;5', rendered.split('<details')[0])
        self.assertIn('self.size() &lt; 5', rendered)
        self.assertIn('<code>.items</code>', rendered)

    def test_plugin_notices_follow_chart_installation_rules(self):
        plugins = set((apiref.ROOT / 'hack/chart/plugin-crds.txt').read_text().splitlines())
        self.assertTrue(plugins)
        actual = set()
        for source, crd in apiref.load_crd_files(apiref.ROOT / 'config/crd/bases'):
            page = self.pages['reference/api/' + apiref.kind_filename(crd)]
            if 'pluginKinds.enabled' in page.split('## Example', 1)[0]:
                actual.add(source.name)
        self.assertEqual(plugins, actual)

    def test_long_rule_sets_can_be_expanded(self):
        page = self.pages['reference/api/secrets-databaseconnection.md']
        self.assertRegex(page, r'<summary>[0-9]+ validation rules</summary>')
        self.assertIn('pluginName is immutable', page)

    def test_field_permalinks_are_unique_and_resolve_on_every_kind(self):
        for crd in self.crds:
            page = self.pages['reference/api/' + apiref.kind_filename(crd)]
            anchors = re.findall(r'id="(field-[^"]+)"', page)
            self.assertEqual(len(anchors), page.count('<tr><td>'))
            self.assertEqual(len(anchors), len(set(anchors)))
            self.assertEqual(set(anchors), set(re.findall(r'href="#(field-[^"]+)"', page)))

    def test_required_summary_respects_optional_ancestors_and_defaults(self):
        page = self.pages['reference/api/auth-jwtauthconfig.md']
        summary = page.split('## Example', 1)[0]
        self.assertIn('href="#field-spec-connectionRef-name"', summary)
        self.assertNotIn('href="#field-spec-oidcClientSecretSecretRef-key"', summary)
        self.assertNotIn('href="#field-spec-mountPath"', summary)
        self.assertIn('id="field-spec-oidcClientSecretSecretRef-key"', page)
        self.assertIn('set exactly one of oidcDiscoveryURL', page)
        self.assertIn('id="field-status-conditions-item-type"', page)

    def test_field_permalinks_are_scoped_to_api_version(self):
        schema = {'properties': {'spec': {'type': 'object'}}}
        crd = {'spec': {'group': 'example.org', 'scope': 'Namespaced',
                        'names': {'kind': 'Widget', 'plural': 'widgets'},
                        'versions': [{'name': v, 'schema': {'openAPIV3Schema': schema}}
                                     for v in ('v1', 'v2')]}}
        body = apiref.kind_section(crd)
        for version in ('v1', 'v2'):
            self.assertIn(f'id="field-{version}-spec"', body)

    def test_downloads_match_exact_crd_bytes_and_page_digest(self):
        for source, crd in apiref.load_crd_files(apiref.ROOT / 'config/crd/bases'):
            schema = self.pages[f'reference/schemas/{source.name}'].encode('utf-8')
            self.assertEqual(schema, source.read_bytes())
            page = self.pages['reference/api/' + apiref.kind_filename(crd)]
            self.assertIn(f'](../schemas/{source.name})', page)
            self.assertIn(hashlib.sha256(schema).hexdigest(), page)

    def test_field_tables_have_three_columns_and_inline_facts(self):
        page = self.pages['reference/api/sys-baonamespace.md']
        self.assertIn('<div class="api-fields">', page)
        self.assertIn('<thead><tr><th>Field</th><th>Type</th><th>Description</th></tr></thead>', page)
        self.assertNotIn('<details>', page)
        self.assertNotIn('`custom_metadata`', page)
        self.assertIn('<code>custom_metadata</code>', page)
        self.assertIn('Default: <code>Create</code> · One of: <code>Create</code>', page)
        for row in re.findall(r'^<tr><td>.*</td></tr>$', page, re.M):
            self.assertEqual(row.count('<td>'), 3, row)

    def test_status_guidance_and_generation_examples(self):
        for name, group in [('baoconnection', 'core'), ('baonamespace', 'sys'),
                            ('kvsecretmetadata', 'secrets'), ('transitkey', 'secrets'),
                            ('pkiissuer', 'secrets'), ('databasestaticrole', 'secrets'),
                            ('ldapsecretsstaticrole', 'secrets'), ('jwtauthrole', 'auth'),
                            ('certauthcrl', 'auth')]:
            page = self.pages[f'reference/api/{group}-{name}.md']
            self.assertIn('### Status and recovery', page)
            guidance = page.split('### Status and recovery', 1)[1].split('\n## ', 1)[0]
            self.assertRegex(guidance, r'(?i)generation')
        note = (apiref.ROOT / 'hack/docs/resource-notes/transitkey.md').read_text()
        examples = re.findall(r'```yaml[^\n]*\n(.*?)\n```', note, re.S)
        self.assertEqual(len(examples), 2)
        results = []
        for raw in examples:
            obj = yaml.safe_load(raw)
            conditions = {c['type']: c for c in obj['status']['conditions']}
            self.assertEqual(set(conditions), {'Ready', 'Synced'})
            results.append(all(c['status'] == 'True' and c['observedGeneration'] == obj['metadata']['generation']
                               for c in conditions.values()))
        self.assertEqual(results, [True, False])

    def test_published_group_anchors_remain_and_link_to_full_reference(self):
        for crd in self.crds:
            group = apiref.short_group(crd['spec']['group'])
            kind = crd['spec']['names']['kind']
            page = self.pages[f'reference/api/{group}.md']
            self.assertIn('\n## ' + kind + '\n', page)
            self.assertIn('](' + apiref.kind_filename(crd) + ')', page)
            self.assertNotIn('## Fields', page)
        self.assertLess(len(self.pages['reference/api/auth.md']), 25000)

    def test_catalogue_links_every_crd_and_does_not_link_untyped_features(self):
        catalogue = (apiref.ROOT / 'docs/kinds.md').read_text()
        for crd in self.crds:
            kind = crd['spec']['names']['kind']
            target = 'reference/api/' + apiref.kind_filename(crd)
            self.assertIn(f'[`{kind}`]({target})', catalogue)
        for target in re.findall(r'\]\((reference/api/[^)#]+)', catalogue):
            self.assertIn(target, self.pages)

    def test_gallery_links_to_per_kind_fields(self):
        pages = examplesref.pages(apiref.ROOT)
        for crd in self.crds:
            group = apiref.short_group(crd['spec']['group'])
            self.assertIn('../api/' + apiref.kind_filename(crd), pages[f'reference/examples/{group}.md'])


if __name__ == '__main__':
    unittest.main()
