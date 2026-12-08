// Publishes stored in the history store, oldest first.
MATCH (s:Snapshot)
RETURN s.key AS key, s.date AS date, s.stamp AS stamp, s.hasBranch AS hasBranch,
       s.entities AS entities, s.direct AS direct, s.ultimate AS ultimate, s.branch AS branch
ORDER BY s.key
