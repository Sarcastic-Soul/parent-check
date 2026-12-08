// Likely missing parent links for one LIVE_CONFLICT pair (child $lei, reported ultimate $ultimate).
// One row per chain top T (a chain member with no direct parent). For each T the shortlist is:
//   the ultimate parent U itself, plus every entity that reports U as its ultimate parent AND
//   chains up to U (a real member of U's group), minus chain members, T itself and anything
//   below T (linking T to those would loop).
// Order: U first, then fewest hops to U, then name, then LEI. This order is a stable
// tie-break, not a ranking of likelihood. $cap limits the list; `total` is the full size.
// $live = registration statuses that count as live (candidates must be live).
// Chain facts are computed in a CALL subquery (pattern predicates in list comprehensions hit
// Relate's 256 MB limit on this graph).
MATCH (c:Entity {lei: $lei})
MATCH (u:Entity {lei: $ultimate})
CALL (c) {
  MATCH ANY SHORTEST (c)-[:DIRECT_PARENT]->{1,50}(x:Entity)
  WITH DISTINCT x
  OPTIONAL MATCH (x)-[:DIRECT_PARENT]->(above:Entity)
  WITH x, count(above) = 0 AS isTop
  RETURN collect(x) AS chain, collect(CASE WHEN isTop THEN x END) AS tops
}
UNWIND tops AS t
CALL (t, u, chain) {
  CALL (t, u, chain) {
    MATCH (u)
    WHERE u <> t AND NOT u IN chain AND coalesce(u.regStatus, '') IN $live
      AND NOT EXISTS { (u)-[:DIRECT_PARENT]->{1,50}(t) }
    RETURN u AS m, 0 AS depth
    UNION
    MATCH (m:Entity)-[:ULTIMATE_PARENT]->(u)
    WHERE m <> t AND NOT m IN chain AND coalesce(m.regStatus, '') IN $live
      AND NOT EXISTS { (m)-[:DIRECT_PARENT]->{1,50}(t) }
    MATCH p = ANY SHORTEST (m)-[:DIRECT_PARENT]->{1,50}(u)
    RETURN m, length(p) AS depth
  }
  WITH m, depth
  ORDER BY depth, coalesce(m.name, ''), m.lei
  RETURN count(m) AS total,
         collect({lei: m.lei, name: m.name, country: m.country, depth_to_U: depth})[0..$cap] AS candidates
}
RETURN t.lei AS top, t.name AS topName, t.country AS topCountry, t.directException AS topException,
       EXISTS { (t)-[:ULTIMATE_PARENT]->(u) } AS topReportsU,
       u.lei AS ultimate, u.name AS ultimateName, u.country AS ultimateCountry,
       total, candidates
ORDER BY t.lei
