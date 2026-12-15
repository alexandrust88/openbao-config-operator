def nonblank: type == "string" and test("\\S");
def identified: (.["@id"] | nonblank) or any(.identifiers[]?; nonblank);

.["@context"] == "https://openvex.dev/ns/v0.2.0" and
(.["@id"] | nonblank) and (.author | nonblank) and
(.statements | type == "array") and
all(.statements[];
  ((.vulnerability.name | nonblank) or (.vulnerability["@id"] | nonblank)) and
  (.products | type == "array" and length > 0 and all(.[]; identified)) and
  (if .status == "not_affected" then
     (.impact_statement | nonblank) or
     (.justification | IN("component_not_present", "vulnerable_code_not_present",
       "vulnerable_code_not_in_execute_path", "vulnerable_code_cannot_be_controlled_by_adversary",
       "inline_mitigations_already_exist"))
   elif .status == "affected" then (.action_statement | nonblank)
   else .status == "fixed" or .status == "under_investigation" end))
