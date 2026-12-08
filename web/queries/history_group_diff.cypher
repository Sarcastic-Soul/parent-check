// Group of $lei at two publishes ($from, $to are snapshot keys).
// chainFrom/chainTo : entities whose direct-parent chain reaches $lei at that date
// fieldFrom/fieldTo : entities that name $lei as their ultimate parent at that date
// links             : DIRECT_PARENT links of those entities present at exactly one of the dates
//                     (removed = only at $from, added = only at $to)
// (anchored at the group top and walked downward: the filtered path is slow the other way round)
// names             : lei -> name for every entity mentioned
MATCH (g:Entity {lei: $lei})
CALL (g) {
  OPTIONAL MATCH ANY SHORTEST (g)(()<-[r:DIRECT_PARENT WHERE $from IN r.snaps]-()){1,50}(m:Entity)
  RETURN collect(DISTINCT m.lei) AS chainFrom
}
CALL (g) {
  OPTIONAL MATCH ANY SHORTEST (g)(()<-[r:DIRECT_PARENT WHERE $to IN r.snaps]-()){1,50}(m:Entity)
  RETURN collect(DISTINCT m.lei) AS chainTo
}
CALL (g) {
  OPTIONAL MATCH (m:Entity)-[r:ULTIMATE_PARENT]->(g) WHERE $from IN r.snaps
  RETURN collect(DISTINCT m.lei) AS fieldFrom
}
CALL (g) {
  OPTIONAL MATCH (m:Entity)-[r:ULTIMATE_PARENT]->(g) WHERE $to IN r.snaps
  RETURN collect(DISTINCT m.lei) AS fieldTo
}
WITH g, chainFrom, chainTo, fieldFrom, fieldTo,
     [g.lei] + chainFrom + chainTo + fieldFrom + fieldTo AS ids
CALL (ids) {
  UNWIND ids AS id
  WITH DISTINCT id
  MATCH (a:Entity {lei: id})-[r:DIRECT_PARENT]->(b:Entity)
  WHERE ($from IN r.snaps) <> ($to IN r.snaps)
  RETURN collect({child: a.lei, childName: a.name, parent: b.lei, parentName: b.name,
                  change: CASE WHEN $to IN r.snaps THEN 'added' ELSE 'removed' END,
                  parentInGroup: b.lei IN ids}) AS links
}
CALL (ids) {
  MATCH (n:Entity) WHERE n.lei IN ids
  RETURN collect({lei: n.lei, name: n.name}) AS names
}
RETURN g {.lei, .name, .country} AS group, chainFrom, chainTo, fieldFrom, fieldTo, links, names
