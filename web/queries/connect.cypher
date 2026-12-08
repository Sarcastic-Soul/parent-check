// How are $a and $b connected? Shortest path over direct-parent and branch links, either direction.
// No row = no link between the two groups. `froms[i]` is the entity the i-th link points away from
// (the child or branch), so the other end of that link is the owner.
MATCH (a:Entity {lei: $a}), (b:Entity {lei: $b})
MATCH p = ANY SHORTEST (a)-[:DIRECT_PARENT|BRANCH_OF]-+(b)
RETURN [n IN nodes(p) | n {.lei, .name, .country, .regStatus}] AS nodes,
       [r IN relationships(p) | type(r)] AS types,
       [r IN relationships(p) | startNode(r).lei] AS froms
