// Same rules as verdicts.cypher, as of snapshot $snap (a key such as '20260909').
// Chain, ultimate claims, branch links, statuses and exceptions all come from that publish:
// an edge counts when $snap IN r.snaps; per-date properties are read as x[$reg] / x[$dex].
// $reg = 'reg_<snap>', $dex = 'dex_<snap>'. $leis = optional list to restrict children.
// BRANCH_GAP needs branch links, which only some publishes have (see history.py).
// Note: no pattern predicates inside list comprehensions (256 MB limit); chain facts are
// computed inside the subquery.
MATCH (c:Entity)-[ru:ULTIMATE_PARENT]->(u:Entity)
WHERE $snap IN ru.snaps AND ($leis IS NULL OR c.lei IN $leis)
  AND EXISTS { (c)-[d:DIRECT_PARENT WHERE $snap IN d.snaps]->() }
CALL (c, u) {
  MATCH ANY SHORTEST (c)(()-[r:DIRECT_PARENT WHERE $snap IN r.snaps]->()){1,50}(x:Entity)
  WITH DISTINCT x
  OPTIONAL MATCH (x)-[a:DIRECT_PARENT WHERE $snap IN a.snaps]->(above:Entity)
  WITH x, count(above) = 0 AS isTop
  OPTIONAL MATCH (x)-[xr:ULTIMATE_PARENT WHERE $snap IN xr.snaps]->(xu:Entity)
  WITH x, isTop, collect(xu.lei) AS xUlt
  OPTIONAL MATCH (x)-[br:BRANCH_OF WHERE $snap IN br.snaps]->(h:Entity)
  WITH x, isTop, xUlt,
       count(CASE WHEN h = u OR EXISTS { (h)(()-[hr:DIRECT_PARENT WHERE $snap IN hr.snaps]->()){1,50}(u) } THEN 1 END) > 0 AS branchToU
  RETURN collect(x) AS chain,
         collect(CASE WHEN isTop AND x[$dex] IS NOT NULL THEN xUlt END) AS gapUlts,
         count(CASE WHEN isTop AND branchToU THEN 1 END) > 0 AS branchGap
}
RETURN c.lei AS child, u.lei AS ultimate,
  CASE
    WHEN c IN chain THEN 'CYCLE'
    WHEN u IN chain AND EXISTS { (u)-[ud:DIRECT_PARENT WHERE $snap IN ud.snaps]->() } THEN 'OVERSHOOT'
    WHEN u IN chain THEN 'OK'
    WHEN any(l IN gapUlts WHERE u.lei IN l) THEN 'BENIGN_GAP'
    WHEN branchGap THEN 'BRANCH_GAP'
    WHEN any(x IN [c, u] + chain WHERE NOT coalesce(x[$reg], '') IN $live) THEN 'STALE'
    ELSE 'LIVE_CONFLICT'
  END AS verdict
