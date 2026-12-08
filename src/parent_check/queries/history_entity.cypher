// One entity as of snapshot $snap: status, exceptions, parent links, ultimate claims,
// branch links and the tops of its direct-parent chain. Returns no row when the entity
// is not in that publish. Subqueries, not pattern comprehensions (256 MB limit).
MATCH (e:Entity {lei: $lei})
WHERE $snap IN e.snaps
CALL (e) {
  OPTIONAL MATCH (e)-[r:DIRECT_PARENT WHERE $snap IN r.snaps]->(p:Entity)
  RETURN collect(CASE WHEN p IS NULL THEN NULL ELSE p {.lei, .name, .country, regStatus: p[$reg]} END) AS directParents
}
CALL (e) {
  OPTIONAL MATCH (e)-[r:ULTIMATE_PARENT WHERE $snap IN r.snaps]->(p:Entity)
  RETURN collect(CASE WHEN p IS NULL THEN NULL ELSE p {.lei, .name, .country, regStatus: p[$reg]} END) AS ultimateParents
}
CALL (e) {
  OPTIONAL MATCH (e)-[r:BRANCH_OF WHERE $snap IN r.snaps]->(p:Entity)
  RETURN collect(CASE WHEN p IS NULL THEN NULL ELSE p {.lei, .name, .country, regStatus: p[$reg]} END) AS branchOf
}
CALL (e) {
  OPTIONAL MATCH ANY SHORTEST (e)(()-[r:DIRECT_PARENT WHERE $snap IN r.snaps]->()){1,50}(x:Entity)
  WITH DISTINCT x
  OPTIONAL MATCH (x)-[a:DIRECT_PARENT WHERE $snap IN a.snaps]->(above:Entity)
  WITH x, count(above) = 0 AS isTop
  RETURN count(x) AS chainSize,
         collect(CASE WHEN isTop THEN x {.lei, .name, .country, regStatus: x[$reg], directException: x[$dex]} END) AS tops
}
RETURN e.lei AS lei, e.name AS name, e[$reg] AS regStatus, e[$dex] AS directException,
       e[$uex] AS ultimateException, directParents, ultimateParents, branchOf, tops, chainSize
