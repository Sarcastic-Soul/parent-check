// Verdict for every entity that reports both a direct and an ultimate parent.
// Rules: see reference.py docstring. $leis = optional list to restrict the children.
// $live = registration statuses that count as live.
// Note: pattern predicates inside list comprehensions hit Relate's 256 MB value limit
// on this graph, so everything about chain members is computed inside the subquery.
MATCH (c:Entity)-[:ULTIMATE_PARENT]->(u:Entity)
WHERE ($leis IS NULL OR c.lei IN $leis) AND EXISTS { (c)-[:DIRECT_PARENT]->() }
CALL (c, u) {
  MATCH ANY SHORTEST (c)-[:DIRECT_PARENT]->{1,50}(x:Entity)
  WITH DISTINCT x
  OPTIONAL MATCH (x)-[:DIRECT_PARENT]->(above:Entity)
  WITH x, count(above) = 0 AS isTop
  OPTIONAL MATCH (x)-[:ULTIMATE_PARENT]->(xu:Entity)
  WITH x, isTop, collect(xu.lei) AS xUlt
  OPTIONAL MATCH (x)-[:BRANCH_OF]->(h:Entity)
  WITH x, isTop, xUlt,
       count(CASE WHEN h = u OR EXISTS { (h)-[:DIRECT_PARENT]->{1,50}(u) } THEN 1 END) > 0 AS branchToU
  RETURN collect(x) AS chain,
         collect(CASE WHEN isTop AND x.directException IS NOT NULL THEN xUlt END) AS gapUlts,
         count(CASE WHEN isTop AND branchToU THEN 1 END) > 0 AS branchGap
}
RETURN c.lei AS child, u.lei AS ultimate,
  CASE
    WHEN c IN chain THEN 'CYCLE'
    WHEN u IN chain AND EXISTS { (u)-[:DIRECT_PARENT]->() } THEN 'OVERSHOOT'
    WHEN u IN chain THEN 'OK'
    WHEN any(l IN gapUlts WHERE u.lei IN l) THEN 'BENIGN_GAP'
    WHEN branchGap THEN 'BRANCH_GAP'
    WHEN any(x IN [c, u] + chain WHERE NOT coalesce(x.regStatus, '') IN $live) THEN 'STALE'
    ELSE 'LIVE_CONFLICT'
  END AS verdict
