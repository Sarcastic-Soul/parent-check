# Parent Check against a real Neo4j: transcript

Run on 2026-12-08, Linux laptop, Docker 29, `relate` 1.5.0, `DO_NOT_TRACK=1`.
The password is a throwaway made for this run and is not shown. Output is trimmed
(`...`); numbers are as printed.

## 1. Load the whole register

```console
$ docker compose -f neo4j/docker-compose.yml down -v          # start clean
$ neo4j/load.sh                                               # NEO4J_PASSWORD set in the environment
>> export CSVs from store/gleif.rl                            # 13 s, 4 files, 41 MB
importing data/csv/store-export
>> neo4j-admin import
(1/4) Node import COMPLETED in 2s 943ms
(2/4) Relationship import COMPLETED in 11s 732ms
(3/4) Relationship linking COMPLETED in 26s 863ms
(4/4) Post processing COMPLETED in 17s 556ms
IMPORT DONE in 1m 1s 695ms.
Imported:
  185456 nodes
  262134 relationships
  2640196 properties
   (76 s)
>> start neo4j, wait until healthy
   (47 s)
>> schema
   (57 s)
```

Whole script: 3 min 13 s. Version and counts (`cypher-shell` in the container):

```console
$ cypher-shell "CALL dbms.components() YIELD name, versions, edition RETURN name, versions[0] AS version, edition"
name, version, edition
"Neo4j Kernel", "2026.10.2", "community"
"Cypher", "5", ""
$ cypher-shell "MATCH ()-[r]->() RETURN type(r) AS rel, count(*) AS n ORDER BY rel"
"BRANCH_OF", 163
"DIRECT_PARENT", 127896
"ULTIMATE_PARENT", 134075
$ cypher-shell "SHOW CONSTRAINTS YIELD name, type RETURN name, type"
"entity_lei", "NODE_PROPERTY_UNIQUENESS"
"finding_id", "NODE_PROPERTY_UNIQUENESS"
```

185,456 entities and 262,134 relationships: identical to `store/gleif.rl`.

## 2. Pull one group, check offline, push the findings

```console
$ export NEO4J_URI=http://127.0.0.1:7474 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=... NEO4J_DATABASE=neo4j
$ python -m parent_check.sync pull 335800YLT7FVL71YN622 --dest data/tata.rl      # 0.2 s (warm)
{ "name": "TATA SONS PRIVATE LIMITED", "nodes": 72, "rels": 137, "members": 71, "pull_seconds": 0.18 }

$ python -m parent_check.sync check data/tata.rl                                 # offline, 0.2 s
{ "head": "335800YLT7FVL71YN622", "checked": 66, "verdicts": { "OK": 65, "BRANCH_GAP": 1 }, "findings": 1 }

$ python -m parent_check.sync push data/tata.rl                                  # dry run
{ "dryRun": true, "entities": [ Entity: created 1 (policy skip), Finding: created 1, (Finding)-[:ABOUT]->(Entity): created 1 ],
  "rowsSent": 0 }

$ python -m parent_check.sync push data/tata.rl --real                           # 3.8 s
{ "dryRun": false, ... Entity: skipped 1 (policy), Finding: created 1, ABOUT: created 1,
  "statementsSent": 2, "rowsSent": 2 }

$ python -m parent_check.sync push data/tata.rl --real                           # again: idempotent, 3.2 s
{ "dryRun": false, ... Entity: skipped 1, Finding: created 0 updated 1, ABOUT: created 0 updated 1,
  "rowsSent": 2 }
```

The findings, read in Neo4j:

```console
$ cypher-shell "MATCH (f:Finding)-[:ABOUT]->(e:Entity) RETURN e.lei AS lei, e.name AS name, f.verdict AS verdict, f.reason AS reason, f.checkedAt AS checkedAt"
lei, name, verdict, reason, checkedAt
"335800Z51O14ZLJFOC20", "TATA SONS & CONSULTANCY SERVICES EMPLOYEES WELFARE TRUST", "BRANCH_GAP", "Chain stops at Tata Consultancy Services Limited, an international branch of TATA CONSULTANCY SERVICES LIMITED (IN), which itself chains up to the reported ultimate parent", "2026-12-08T09:44:31Z"
$ cypher-shell "MATCH (f:Finding) RETURN count(f) AS findings"
findings
1
```

Two pushes, one `:Finding`.

## 3. Verdicts of the pulled group equal the full register

`group_verdicts()` on each pulled file against the same call on a copy of
`store/gleif.rl` (the full register):

```
Ventient Energy  213800OGSE3XN3HYLZ95 nodes=   18 rels=   32 members=   15 verdicts=15  equal=True {'LIVE_CONFLICT': 15}
Tata Sons        335800YLT7FVL71YN622 nodes=   72 rels=  137 members=   71 verdicts=66  equal=True {'OK': 65, 'BRANCH_GAP': 1}
Goldman Sachs    784F5XWPLTWKTBV3E584 nodes=  558 rels= 1026 members=  552 verdicts=475 equal=True {'OK': 437, 'BENIGN_GAP': 32, 'STALE': 6}
Morgan Stanley   IGJSJL3JD5P30I6NJZ34 nodes= 1024 rels= 2011 members= 1020 verdicts=992 equal=True {'OK': 773, 'STALE': 10, 'BENIGN_GAP': 209}
```

This check found a real bug: the first real-Neo4j run said `LIVE_CONFLICT` for the
Tata Sons Welfare Trust, the full register says `BRANCH_GAP`. The pull did not copy
`BRANCH_OF` edges. Fixed in `sync.pull_query()`; two new unit tests (heads `J9`,
`K9`) failed before the fix and pass now.

## 4. Typos and unchecked files

```console
$ python -m parent_check.sync check data/tata-typo.rl
error: data/tata-typo.rl not found: file must be an existing .rl made by `sync pull`
$ python -m parent_check.sync push data/tata-typo.rl
error: data/tata-typo.rl not found: file must be an existing .rl made by `sync pull`
$ ls data/tata-typo.rl
ls: cannot access 'data/tata-typo.rl': No such file or directory
$ python -m parent_check.sync push data/u.rl          # pulled, never checked
error: data/u.rl has no Finding nodes and was never checked: run `sync check data/u.rl` first
```

Before the fix, `check` ended in a traceback and `push <typo>` created an empty
`typo.rl` and printed `"rowsSent": 0` with exit code 0.

## 5. Clean up

```console
$ docker compose -f neo4j/docker-compose.yml down -v
$ docker image rm neo4j:2026
```

Disk used by this run: image 648 MB, data volume 674 MB, container layer 321 MB,
CSV export 41 MB.
