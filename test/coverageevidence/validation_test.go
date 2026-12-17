package coverageevidence

import (
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func TestSchemaLeaves(t *testing.T) {
	input := schema{Properties: map[string]schema{
		"nested":  {Properties: map[string]schema{"enabled": {}}},
		"members": {Items: &schema{Properties: map[string]schema{"name": {}}}},
		"labels":  {}, "values": {Items: &schema{}},
	}}
	want := []string{"spec.labels", "spec.members[].name", "spec.nested.enabled", "spec.values"}
	if got := schemaFields(input, "spec"); !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestEvidenceValidation(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "sample_test.go"), []byte("package sample\nfunc TestRemoteValue(t *testing.T) { _ = \"value\" }\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "other_test.go"), []byte("package sample\n// value appears only in a comment\nfunc TestOther(t *testing.T) {}\n"), 0600); err != nil {
		t.Fatal(err)
	}
	f := field{"test.example/v1", "Example", "spec.value"}
	valid := evidence{f, "readback-test", "sample_test.go#TestRemoteValue", "Compares the remote value", "Only one supported value; no run result recorded"}
	type validationCase struct {
		name string
		rows []evidence
		want string
	}
	cases := make([]validationCase, 0, 15)
	cases = append(cases,
		validationCase{"valid", []evidence{valid}, ""},
		validationCase{"unknown", []evidence{{Field: f, Class: "unknown", Limitation: "Not audited"}}, ""},
		validationCase{"missing", nil, "unrecorded field"},
		validationCase{"duplicate", []evidence{valid, valid}, "duplicate field"},
	)
	for _, mutation := range []struct {
		name, want string
		change     func(*evidence)
	}{
		{"stale", "stale or invalid", func(r *evidence) { r.Field.Path = "spec.removed" }},
		{"invented-class", "invalid evidence class", func(r *evidence) { r.Class = "fully-covered" }},
		{"missing-file", "no such file", func(r *evidence) { r.Reference = "missing_test.go#TestRemoteValue" }},
		{"missing-symbol", "not found", func(r *evidence) { r.Reference = "sample_test.go#TestMissing" }},
		{"field-not-named", "does not name field", func(r *evidence) { r.Reference = "other_test.go#TestOther" }},
		{"escaping-path", "repository-relative", func(r *evidence) { r.Reference = "../sample_test.go#TestRemoteValue" }},
		{"temporary-path", "repository-relative", func(r *evidence) { r.Reference = ".tmp/sample_test.go#TestRemoteValue" }},
		{"no-test-symbol", "requires", func(r *evidence) { r.Reference = "sample_test.go" }},
		{"no-assertion", "missing assertion", func(r *evidence) { r.Assertion = "" }},
		{"no-limit", "missing limitation", func(r *evidence) { r.Limitation = "" }},
		{"unknown-with-proof", "must not claim", func(r *evidence) { r.Class = "unknown" }},
	} {
		row := valid
		mutation.change(&row)
		cases = append(cases, validationCase{mutation.name, []evidence{row}, mutation.want})
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			err := validate(root, []field{f}, tc.rows)
			if tc.want == "" {
				if err != nil {
					t.Fatal(err)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("got %v; want %q", err, tc.want)
			}
		})
	}
}

func TestLedgerUpdatePreservesEvidence(t *testing.T) {
	path := filepath.Join(t.TempDir(), "ledger.csv")
	f := field{"test.example/v1", "Example", "spec.value"}
	added := field{f.APIVersion, f.Kind, "spec.added"}
	row := evidence{f, "fixture", "example.yaml", "Non-default value present", "Not runtime evidence"}
	if err := writeLedger(path, []field{f, added}, []evidence{row}); err != nil {
		t.Fatal(err)
	}
	rows, err := readLedger(path)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 2 || rows[0] != row || rows[1].Class != "unknown" {
		t.Fatalf("update changed evidence: %+v", rows)
	}
	if err := writeLedger(path, []field{added}, rows); err == nil {
		t.Fatal("silently removed stale evidence")
	}
	if err := writeLedger(path, []field{f}, []evidence{row, row}); err == nil {
		t.Fatal("silently removed duplicate evidence")
	}
}

func TestFixtureEvidenceRequiresMatchingLeaf(t *testing.T) {
	root := t.TempDir()
	fixture := "apiVersion: other.example/v1\nkind: Example\nspec:\n  absent: true\n---\napiVersion: test.example/v1\nkind: Example\nspec:\n  enabled: false\n  entries:\n    - name: first\n"
	if err := os.WriteFile(filepath.Join(root, "fixture.yaml"), []byte(fixture), 0600); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		path    string
		present bool
	}{
		{"spec.enabled", true}, {"spec.entries[].name", true}, {"spec.absent", false}, {"spec.entries[].missing", false},
	} {
		t.Run(tc.path, func(t *testing.T) {
			f := field{"test.example/v1", "Example", tc.path}
			row := evidence{f, "fixture", "fixture.yaml", "Present in fixture", "No runtime proof"}
			err := validate(root, []field{f}, []evidence{row})
			if (err == nil) != tc.present {
				t.Fatalf("present=%v, error=%v", tc.present, err)
			}
		})
	}
}

func TestChainsawEvidenceReference(t *testing.T) {
	root := t.TempDir()
	for path, content := range map[string]string{
		"chainsaw-test.yaml": `kind: Test
spec:
  steps:
    - name: create
      try:
        - apply: {file: sample.yaml}
    - name: read
      try:
        - script: {content: "bao read -field=remote path"}
    - name: escape
      try:
        - apply: {file: ../sample.yaml}
`,
		"sample.yaml": "kind: Demo\nspec: {local: value}\n",
	} {
		if err := os.WriteFile(filepath.Join(root, path), []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct {
		step, leaf string
		valid      bool
	}{
		{"create", "local", true}, {"read", "remote", true}, {"create", "remote", false}, {"read", "rem", false},
		{"escape", "local", false}, {"missing", "remote", false}, {"", "remote", false},
	} {
		err := referenceExists(root, "chainsaw-test.yaml#step:"+tc.step, tc.leaf)
		if (err == nil) != tc.valid {
			t.Errorf("%+v: %v", tc, err)
		}
	}
}

func TestEvidenceLeafMatchesWholeFieldNames(t *testing.T) {
	for _, tc := range []struct {
		source string
		want   bool
	}{
		{`package sample; func TestRemoteValue() {}`, false},
		{`package sample; var otherValue = "valueSuffix"`, false},
		{`package sample; var Value int`, true},
		{`package sample; var field = "spec.value"`, true},
		{`package sample; var field = "value"`, true},
	} {
		source, err := parser.ParseFile(token.NewFileSet(), "sample_test.go", tc.source, 0)
		if err != nil {
			t.Fatal(err)
		}
		if got := namesLeaf(source, "value"); got != tc.want {
			t.Errorf("%q: got %v, want %v", tc.source, got, tc.want)
		}
	}
}
