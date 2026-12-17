package coverageevidence

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"

	k8syaml "k8s.io/apimachinery/pkg/util/yaml"
	"sigs.k8s.io/yaml"
)

type schema struct {
	Properties map[string]schema `json:"properties"`
	Items      *schema           `json:"items"`
}

type field struct{ APIVersion, Kind, Path string }

type evidence struct {
	Field                                   field
	Class, Reference, Assertion, Limitation string
}

var header = []string{"api_version", "kind", "field", "evidence_class", "reference", "assertion", "limitation"}

func schemaFields(s schema, prefix string) []string {
	var paths []string
	for name, child := range s.Properties {
		path := prefix + "." + name
		switch {
		case len(child.Properties) > 0:
			paths = append(paths, schemaFields(child, path)...)
		case child.Items != nil && len(child.Items.Properties) > 0:
			paths = append(paths, schemaFields(*child.Items, path+"[]")...)
		default:
			paths = append(paths, path)
		}
	}
	slices.Sort(paths)
	return paths
}

func inventory(root string) ([]field, error) {
	files, err := filepath.Glob(filepath.Join(root, "config/crd/bases/*.yaml"))
	if err != nil {
		return nil, err
	}
	if len(files) == 0 {
		return nil, fmt.Errorf("no CRD schemas found")
	}
	var fields []field
	for _, path := range files {
		raw, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		var crd struct {
			Spec struct {
				Group string `json:"group"`
				Names struct {
					Kind string `json:"kind"`
				} `json:"names"`
				Versions []struct {
					Name   string `json:"name"`
					Schema struct {
						OpenAPI schema `json:"openAPIV3Schema"`
					} `json:"schema"`
				} `json:"versions"`
			} `json:"spec"`
		}
		if err := yaml.Unmarshal(raw, &crd); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		for _, version := range crd.Spec.Versions {
			spec, ok := version.Schema.OpenAPI.Properties["spec"]
			if !ok {
				return nil, fmt.Errorf("%s/%s has no spec schema", path, version.Name)
			}
			for _, leaf := range schemaFields(spec, "spec") {
				fields = append(fields, field{crd.Spec.Group + "/" + version.Name, crd.Spec.Names.Kind, leaf})
			}
		}
	}
	return fields, nil
}

func readLedger(path string) ([]evidence, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	records, err := csv.NewReader(bytes.NewReader(raw)).ReadAll()
	if err != nil {
		return nil, err
	}
	if len(records) == 0 || !reflect.DeepEqual(records[0], header) {
		return nil, fmt.Errorf("invalid ledger header")
	}
	var rows []evidence
	for _, r := range records[1:] {
		rows = append(rows, evidence{field{r[0], r[1], r[2]}, r[3], r[4], r[5], r[6]})
	}
	return rows, nil
}

// referenceExists checks the reference; a non-empty leaf requires a test that names the field.
func referenceExists(root, reference, leaf string) error {
	path, symbol, _ := strings.Cut(reference, "#")
	if !filepath.IsLocal(path) || filepath.ToSlash(filepath.Clean(path)) != path || strings.HasPrefix(path, ".tmp/") {
		return fmt.Errorf("reference must be a clean repository-relative tracked source path: %q", reference)
	}
	info, err := os.Stat(filepath.Join(root, path))
	if err != nil {
		return err
	}
	if !info.Mode().IsRegular() {
		return fmt.Errorf("reference is not a regular file: %s", path)
	}
	if leaf == "" && symbol == "" {
		return nil
	}
	if step, ok := strings.CutPrefix(symbol, "step:"); ok && step != "" && filepath.Base(path) == "chainsaw-test.yaml" {
		return chainsawEvidence(filepath.Join(root, path), step, leaf)
	}
	if !strings.HasSuffix(path, "_test.go") || !strings.HasPrefix(symbol, "Test") {
		return fmt.Errorf("test evidence requires _test.go#TestFunction or chainsaw-test.yaml#step:name: %q", reference)
	}
	source, err := parser.ParseFile(token.NewFileSet(), filepath.Join(root, path), nil, 0)
	if err != nil {
		return err
	}
	if leaf != "" && !namesLeaf(source, leaf) {
		return fmt.Errorf("%s does not name field %q in an identifier or string literal", path, leaf)
	}
	for _, decl := range source.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if ok && fn.Recv == nil && fn.Name.Name == symbol {
			return nil
		}
	}
	return fmt.Errorf("test symbol %q not found in %s", symbol, path)
}

func chainsawEvidence(path, name, leaf string) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	var test struct {
		Kind string
		Spec struct {
			Steps []struct {
				Name string
				Try  []map[string]struct {
					File     string
					Content  string
					Resource json.RawMessage
				}
			}
		}
	}
	if err := yaml.Unmarshal(data, &test); err != nil {
		return err
	}
	if test.Kind != "Test" {
		return fmt.Errorf("expected Chainsaw Test in %s", path)
	}
	field := regexp.MustCompile(`(?i)\b` + regexp.QuoteMeta(leaf) + `\b`)
	for _, step := range test.Spec.Steps {
		if step.Name != name {
			continue
		}
		for _, action := range step.Try {
			for _, op := range action {
				if field.MatchString(op.Content) || field.Match(op.Resource) {
					return nil
				}
				if op.File == "" {
					continue
				}
				if !filepath.IsLocal(op.File) {
					return fmt.Errorf("nonlocal fixture %q", op.File)
				}
				parsed, err := fixtureDocuments(filepath.Dir(path), op.File)
				if err != nil {
					return err
				}
				fixture, err := json.Marshal(parsed)
				if err != nil {
					return err
				}
				if field.Match(fixture) {
					return nil
				}
			}
		}
		return fmt.Errorf("step %q does not name field %q", name, leaf)
	}
	return fmt.Errorf("step %q not found in %s", name, path)
}

func namesLeaf(source *ast.File, leaf string) bool {
	leaf = strings.ToLower(leaf)
	found := false
	ast.Inspect(source, func(node ast.Node) bool {
		switch n := node.(type) {
		case *ast.Ident:
			found = found || strings.EqualFold(n.Name, leaf)
		case *ast.BasicLit:
			if n.Kind == token.STRING {
				value, err := strconv.Unquote(n.Value)
				if err == nil {
					for _, part := range strings.FieldsFunc(value, func(r rune) bool {
						return (r < 'a' || r > 'z') && (r < 'A' || r > 'Z') && (r < '0' || r > '9') && r != '_'
					}) {
						found = found || strings.EqualFold(part, leaf)
					}
				}
			}
		}
		return !found
	})
	return found
}

func fixtureDocuments(root, path string) ([]map[string]any, error) {
	raw, err := os.ReadFile(filepath.Join(root, path))
	if err != nil {
		return nil, err
	}
	decoder := k8syaml.NewYAMLOrJSONDecoder(bytes.NewReader(raw), 4096)
	var documents []map[string]any
	for {
		var doc map[string]any
		if err := decoder.Decode(&doc); err != nil {
			if err == io.EOF {
				return documents, nil
			}
			return nil, err
		}
		if doc != nil {
			documents = append(documents, doc)
		}
	}
}

func fieldPresent(value any, parts []string) bool {
	if len(parts) == 0 {
		return true
	}
	object, ok := value.(map[string]any)
	if !ok {
		return false
	}
	name := strings.TrimSuffix(parts[0], "[]")
	child, exists := object[name]
	if !exists {
		return false
	}
	if strings.HasSuffix(parts[0], "[]") {
		items, ok := child.([]any)
		if !ok {
			return false
		}
		for _, item := range items {
			if fieldPresent(item, parts[1:]) {
				return true
			}
		}
		return false
	}
	return fieldPresent(child, parts[1:])
}

func validate(root string, fields []field, rows []evidence) error {
	expected := make(map[field]bool, len(fields))
	for _, f := range fields {
		expected[f] = true
	}
	seen := make(map[field]bool, len(rows))
	fixtures := make(map[string][]map[string]any)
	for _, row := range rows {
		if !expected[row.Field] {
			return fmt.Errorf("stale or invalid field: %+v", row.Field)
		}
		if seen[row.Field] {
			return fmt.Errorf("duplicate field: %+v", row.Field)
		}
		seen[row.Field] = true
		if strings.TrimSpace(row.Limitation) == "" {
			return fmt.Errorf("missing limitation for %+v", row.Field)
		}
		switch row.Class {
		case "unknown":
			if row.Reference != "" || row.Assertion != "" {
				return fmt.Errorf("unknown field must not claim evidence: %+v", row.Field)
			}
		case "fixture", "adapter-test", "readiness", "readback-test", "behavior-test", "admission-test":
			if strings.TrimSpace(row.Assertion) == "" {
				return fmt.Errorf("missing assertion for %+v", row.Field)
			}
			leaf := ""
			if strings.HasSuffix(row.Class, "-test") {
				leaf = strings.TrimSuffix(row.Field.Path[strings.LastIndex(row.Field.Path, ".")+1:], "[]")
			}
			if err := referenceExists(root, row.Reference, leaf); err != nil {
				return fmt.Errorf("%+v: %w", row.Field, err)
			}
			if row.Class == "fixture" {
				documents, ok := fixtures[row.Reference]
				if !ok {
					var err error
					documents, err = fixtureDocuments(root, row.Reference)
					if err != nil {
						return fmt.Errorf("fixture %s: %w", row.Reference, err)
					}
					fixtures[row.Reference] = documents
				}
				found := false
				for _, doc := range documents {
					if doc["apiVersion"] == row.Field.APIVersion && doc["kind"] == row.Field.Kind && fieldPresent(doc, strings.Split(row.Field.Path, ".")) {
						found = true
						break
					}
				}
				if !found {
					return fmt.Errorf("fixture %s does not contain %+v", row.Reference, row.Field)
				}
			}
		default:
			return fmt.Errorf("invalid evidence class %q for %+v", row.Class, row.Field)
		}
	}
	for _, f := range fields {
		if !seen[f] {
			return fmt.Errorf("unrecorded field: %+v; update ledger and review evidence", f)
		}
	}
	return nil
}

func writeLedger(path string, fields []field, rows []evidence) error {
	byField := make(map[field]evidence, len(rows))
	expected := make(map[field]bool, len(fields))
	for _, f := range fields {
		expected[f] = true
	}
	for _, row := range rows {
		if !expected[row.Field] {
			return fmt.Errorf("remove stale field explicitly after review: %+v", row.Field)
		}
		if _, exists := byField[row.Field]; exists {
			return fmt.Errorf("duplicate field: %+v", row.Field)
		}
		byField[row.Field] = row
	}
	records := [][]string{header}
	for _, f := range fields {
		row, ok := byField[f]
		if !ok {
			row = evidence{Field: f, Class: "unknown", Limitation: "Not yet mapped to a named assertion; existing tests may cover this field."}
		}
		records = append(records, []string{f.APIVersion, f.Kind, f.Path, row.Class, row.Reference, row.Assertion, row.Limitation})
	}
	output, err := os.Create(path)
	if err != nil {
		return err
	}
	writer := csv.NewWriter(output)
	writeErr := writer.WriteAll(records)
	closeErr := output.Close()
	if writeErr != nil {
		return writeErr
	}
	return closeErr
}

func TestSpecFieldEvidence(t *testing.T) {
	root := filepath.Join("..", "..")
	path := filepath.Join(root, "hack/coverage-evidence/spec-fields.csv")
	fields, err := inventory(root)
	if err != nil {
		t.Fatal(err)
	}
	rows, err := readLedger(path)
	update := os.Getenv("UPDATE_COVERAGE_EVIDENCE") == "1"
	if err != nil && (!update || !os.IsNotExist(err)) {
		t.Fatal(err)
	}
	if update {
		if err := writeLedger(path, fields, rows); err != nil {
			t.Fatal(err)
		}
		rows, err = readLedger(path)
		if err != nil {
			t.Fatal(err)
		}
	}
	if err := validate(root, fields, rows); err != nil {
		t.Fatal(err)
	}
	counts := map[string]int{}
	for _, row := range rows {
		counts[row.Class]++
	}
	report, err := json.Marshal(counts)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("%d spec leaves inventoried; evidence links (not live pass rates): %s", len(rows), report)
}
