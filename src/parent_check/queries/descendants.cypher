// Every entity whose direct-parent chain passes through $lei.
MATCH ANY SHORTEST (m:Entity)-[:DIRECT_PARENT]->{1,50}(p:Entity {lei: $lei})
RETURN collect(DISTINCT m.lei) AS leis
