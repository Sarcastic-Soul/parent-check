// Run once on the central Neo4j after the import (load.sh does it).
CREATE CONSTRAINT entity_lei IF NOT EXISTS FOR (e:Entity) REQUIRE e.lei IS UNIQUE;
CREATE CONSTRAINT finding_id IF NOT EXISTS FOR (f:Finding) REQUIRE f.id IS UNIQUE;
CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name];
CREATE INDEX entity_country IF NOT EXISTS FOR (e:Entity) ON (e.country);
