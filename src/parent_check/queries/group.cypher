// Group of $lei two ways: by walking the direct-parent chain (graph) vs by the reported ultimate-parent field (flat).
MATCH (g:Entity {lei: $lei})
CALL (g) {
  OPTIONAL MATCH ANY SHORTEST (m:Entity)-[:DIRECT_PARENT]->{1,50}(g)
  RETURN collect(DISTINCT m.lei) AS byChain
}
CALL (g) {
  OPTIONAL MATCH (m:Entity)-[:ULTIMATE_PARENT]->(g)
  RETURN collect(DISTINCT m.lei) AS byField
}
RETURN g {.lei, .name, .country} AS group,
       size(byChain) AS chainCount, size(byField) AS fieldCount,
       [x IN byChain WHERE NOT x IN byField] AS onlyChain,
       [x IN byField WHERE NOT x IN byChain] AS onlyField
