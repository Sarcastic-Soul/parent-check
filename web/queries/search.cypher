// Fulltext name search, ranked so the company people mean comes first.
// $q fulltext query, $text the plain lower-case words (for the name check), $pool how many
// fulltext hits to rank, $limit how many rows to return.
// Order: (1) name equals the query, then name starts with the query, then the rest; (2) inside
// each of those, hits whose text score is within 25% of the best score there count as equally
// good, and among them the bigger group comes first (members = entities that report it as
// ultimate parent, plus its direct children and grandchildren), so a group head beats its
// subsidiaries; (3) text score; (4) shorter name; (5) LEI, so the order never changes.
MATCH (e:Entity)
SEARCH e IN (FULLTEXT INDEX entity_name FOR $q LIMIT $pool) SCORE AS score
WITH e, score, toLower(e.name) AS lname
WITH e, score,
     CASE WHEN lname = $text THEN 0 WHEN lname STARTS WITH $text THEN 1 ELSE 2 END AS tier
WITH tier, collect({e: e, score: score}) AS hits, max(score) AS top
UNWIND hits AS h
WITH tier, top, h.e AS e, h.score AS score
WITH tier, e, score,
     CASE WHEN score >= 0.75 * top THEN 0 ELSE 1 END AS band,
     COUNT { (e)<-[:ULTIMATE_PARENT]-() } + COUNT { (e)<-[:DIRECT_PARENT]-() }
       + COUNT { (e)<-[:DIRECT_PARENT]-()<-[:DIRECT_PARENT]-() } AS members
RETURN e.lei AS lei, e.name AS name, e.country AS country, e.regStatus AS regStatus, score, members
ORDER BY tier, band, CASE WHEN band = 0 THEN members ELSE 0 END DESC, score DESC, size(e.name), e.lei
LIMIT $limit
