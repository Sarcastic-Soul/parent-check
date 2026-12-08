// Fulltext name search.
MATCH (e:Entity)
SEARCH e IN (FULLTEXT INDEX entity_name FOR $q LIMIT $limit) SCORE AS score
RETURN e.lei AS lei, e.name AS name, e.country AS country, e.regStatus AS regStatus, score
ORDER BY score DESC
