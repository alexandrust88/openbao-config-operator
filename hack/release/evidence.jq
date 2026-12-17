.releases[$tag] as $entry |
if $entry.legacyEvidence == true and ($sha | test("^[a-f0-9]{40}$")) and $entry.commit == $sha
then "legacy" else "current" end
