// One entity: its direct-parent chain (shortest path to each top, plus every chain member), reported ultimate parent, verdict inputs.
MATCH (c:Entity {lei: $lei})
OPTIONAL MATCH (c)-[:ULTIMATE_PARENT]->(u:Entity)
CALL (c) {
  OPTIONAL MATCH p = ANY SHORTEST (c)-[:DIRECT_PARENT]->+(t:Entity)
  WHERE NOT EXISTS { (t)-[:DIRECT_PARENT]->() } AND t <> c
  RETURN collect([n IN nodes(p) | n {.lei, .name, .country, .regStatus, .directException, .ultimateException}]) AS paths
}
OPTIONAL MATCH ANY SHORTEST (c)-[:DIRECT_PARENT]->{1,50}(x:Entity)
WITH c, u, paths, collect(DISTINCT x) AS chain
RETURN c {.lei, .name, .country, .regStatus, .directException, .ultimateException} AS entity,
       u {.lei, .name, .country, .regStatus} AS ultimate,
       paths,
       [x IN chain | x {.lei, .name, .regStatus}] AS chainNodes,
       size(chain) > 0 AS hasDirect,
       u IN chain AS ultimateOnChain,
       c IN chain AS cycle,
       [t IN chain WHERE NOT EXISTS { (t)-[:DIRECT_PARENT]->() } |
          t {.lei, .name, .regStatus, .directException, .category,
             ultimate: [(t)-[:ULTIMATE_PARENT]->(tu) | tu.lei],
             branchOf: [(t)-[:BRANCH_OF]->(h) | h {.lei, .name, .country,
                         reachesUltimate: h = u OR EXISTS { (h)-[:DIRECT_PARENT]->{1,50}(u) }}]}] AS tops
