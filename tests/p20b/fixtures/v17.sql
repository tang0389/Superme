-- Schema 17 (HEAD 98ac288, v0.27.0, git archive HEAD src) after: entries A (codex, verified, a version detail), B superseded by A (claude-code, reason), C disabled by the user, D pinned then superseded by the user; topic "Local stores" citing A and B; graph written by codex without sources (direction, technique DAPO belongs_to it, problem Entropy collapse, finding Entropy falls early, DAPO solves and the finding reveals the problem), paper DAPO attached to DAPO and cited by problem Length bias; iterdump without the rows read back from the external-content FTS table.
BEGIN TRANSACTION;
CREATE TABLE api_connections (
	resource_id VARCHAR(36) NOT NULL, 
	base_url TEXT NOT NULL, 
	auth_type VARCHAR(8) NOT NULL, 
	auth_header VARCHAR(128), 
	credential_id VARCHAR(36), 
	headers JSON NOT NULL, 
	endpoints JSON NOT NULL, 
	tested BOOLEAN NOT NULL, 
	last_test_at VARCHAR(32), 
	last_error JSON, 
	PRIMARY KEY (resource_id), 
	CONSTRAINT api_auth_type CHECK (auth_type IN ('none', 'bearer', 'header')), 
	FOREIGN KEY(resource_id) REFERENCES resources (id) ON DELETE CASCADE, 
	FOREIGN KEY(credential_id) REFERENCES credentials (id) ON DELETE RESTRICT
);
CREATE TABLE clients (
	name VARCHAR(64) NOT NULL, 
	version VARCHAR(32), 
	first_seen VARCHAR(32) NOT NULL, 
	last_seen VARCHAR(32) NOT NULL, 
	calls INTEGER NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	PRIMARY KEY (name)
);
INSERT INTO "clients" VALUES('codex','0.1','2026-11-16T06:35:42.713634Z','2026-11-16T06:35:43.284942Z',14,1);
INSERT INTO "clients" VALUES('claude-code','0.1','2026-11-16T06:35:42.798382Z','2026-11-16T06:35:42.798382Z',1,1);
CREATE TABLE credentials (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT credential_name_length CHECK (length(name) BETWEEN 1 AND 80)
);
CREATE TABLE graph_attachments (
	id VARCHAR(36) NOT NULL, 
	paper_id VARCHAR(36) NOT NULL, 
	node_id VARCHAR(36) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (paper_id, node_id, role), 
	FOREIGN KEY(paper_id) REFERENCES graph_papers (id) ON DELETE CASCADE, 
	FOREIGN KEY(node_id) REFERENCES graph_nodes (id) ON DELETE CASCADE
);
INSERT INTO "graph_attachments" VALUES('1e15afa6-3406-43e6-a9e3-272fe3a0fe58','9a5fc0ed-83ee-4572-9c08-14497cb7dbd5','42372cc6-e190-4283-9ea3-2cfb23501fe2','proposes','codex','codex','2026-11-16T06:35:43.234Z','2026-11-16T06:35:43.234Z');
CREATE TABLE graph_identifiers (
	scheme VARCHAR(8) NOT NULL, 
	value VARCHAR(300) NOT NULL, 
	paper_id VARCHAR(36) NOT NULL, 
	PRIMARY KEY (scheme, value), 
	FOREIGN KEY(paper_id) REFERENCES graph_papers (id) ON DELETE CASCADE
);
INSERT INTO "graph_identifiers" VALUES('arxiv','2503.14476','9a5fc0ed-83ee-4572-9c08-14497cb7dbd5');
CREATE TABLE graph_log (
	id INTEGER NOT NULL, 
	time VARCHAR(32) NOT NULL, 
	client VARCHAR(64) NOT NULL, 
	op VARCHAR(8) NOT NULL, 
	kind VARCHAR(12) NOT NULL, 
	item VARCHAR(36) NOT NULL, 
	"before" JSON, 
	"after" JSON, 
	"cascade" JSON, 
	PRIMARY KEY (id)
);
INSERT INTO "graph_log" VALUES(1,'2026-11-16T06:35:42.931Z','codex','create','node','b09e6d9f-a2d2-4e3c-8453-67f6522e1845','null','{"type": "direction", "name": "Reinforcement learning", "name_key": "reinforcement learning", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:42.931Z", "created_by": "codex", "created_at": "2026-11-16T06:35:42.931Z", "id": "b09e6d9f-a2d2-4e3c-8453-67f6522e1845"}',NULL);
INSERT INTO "graph_log" VALUES(2,'2026-11-16T06:35:42.967Z','codex','create','node','42372cc6-e190-4283-9ea3-2cfb23501fe2','null','{"type": "technique", "name": "DAPO", "name_key": "dapo", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:42.967Z", "created_by": "codex", "created_at": "2026-11-16T06:35:42.967Z", "id": "42372cc6-e190-4283-9ea3-2cfb23501fe2"}',NULL);
INSERT INTO "graph_log" VALUES(3,'2026-11-16T06:35:43.005Z','codex','create','node','d778b45d-bfe9-4db0-941d-7a55f0a136f9','null','{"type": "problem", "name": "Entropy collapse", "name_key": "entropy collapse", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.004Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.004Z", "id": "d778b45d-bfe9-4db0-941d-7a55f0a136f9"}',NULL);
INSERT INTO "graph_log" VALUES(4,'2026-11-16T06:35:43.041Z','codex','create','node','447800b2-f6c0-4df5-8f03-fb7ccad5ece4','null','{"type": "finding", "name": "Entropy falls early", "name_key": "entropy falls early", "aliases": [], "description": "", "kind": null, "stage": null, "condition": "GRPO on Qwen2.5-7B", "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.040Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.040Z", "id": "447800b2-f6c0-4df5-8f03-fb7ccad5ece4"}',NULL);
INSERT INTO "graph_log" VALUES(5,'2026-11-16T06:35:43.077Z','codex','create','relation','786fb430-a097-4679-9817-ab9e394eee57','null','{"source": "42372cc6-e190-4283-9ea3-2cfb23501fe2", "type": "belongs_to", "target": "b09e6d9f-a2d2-4e3c-8453-67f6522e1845", "problem": null, "problem_key": "", "condition": null, "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.077Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.077Z", "id": "786fb430-a097-4679-9817-ab9e394eee57"}',NULL);
INSERT INTO "graph_log" VALUES(6,'2026-11-16T06:35:43.115Z','codex','create','relation','fbf97fa9-f1dd-46a1-aa54-c658f768ffc3','null','{"source": "42372cc6-e190-4283-9ea3-2cfb23501fe2", "type": "solves", "target": "d778b45d-bfe9-4db0-941d-7a55f0a136f9", "problem": null, "problem_key": "", "condition": null, "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.115Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.115Z", "id": "fbf97fa9-f1dd-46a1-aa54-c658f768ffc3"}',NULL);
INSERT INTO "graph_log" VALUES(7,'2026-11-16T06:35:43.152Z','codex','create','relation','b2f81951-7b9d-4952-bba4-c745a362750d','null','{"source": "447800b2-f6c0-4df5-8f03-fb7ccad5ece4", "type": "reveals", "target": "d778b45d-bfe9-4db0-941d-7a55f0a136f9", "problem": null, "problem_key": "", "condition": null, "evidence": null, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.152Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.152Z", "id": "b2f81951-7b9d-4952-bba4-c745a362750d"}',NULL);
INSERT INTO "graph_log" VALUES(8,'2026-11-16T06:35:43.193Z','codex','create','paper','9a5fc0ed-83ee-4572-9c08-14497cb7dbd5','null','{"title": "DAPO", "title_key": "dapo", "authors": [], "year": null, "venue": null, "locations": [], "id": "9a5fc0ed-83ee-4572-9c08-14497cb7dbd5", "identifiers": [{"type": "arxiv", "value": "2503.14476"}]}',NULL);
INSERT INTO "graph_log" VALUES(9,'2026-11-16T06:35:43.235Z','codex','create','attachment','1e15afa6-3406-43e6-a9e3-272fe3a0fe58','null','{"paper_id": "9a5fc0ed-83ee-4572-9c08-14497cb7dbd5", "node_id": "42372cc6-e190-4283-9ea3-2cfb23501fe2", "role": "proposes", "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.234Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.234Z", "id": "1e15afa6-3406-43e6-a9e3-272fe3a0fe58"}',NULL);
INSERT INTO "graph_log" VALUES(10,'2026-11-16T06:35:43.273Z','codex','create','node','f54c62ad-fd96-4c34-931d-df2a31a00be6','null','{"type": "problem", "name": "Length bias", "name_key": "length bias", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": {"paper": "9a5fc0ed-83ee-4572-9c08-14497cb7dbd5", "location": null, "quote": null}, "updated_by": "codex", "updated_at": "2026-11-16T06:35:43.273Z", "created_by": "codex", "created_at": "2026-11-16T06:35:43.273Z", "id": "f54c62ad-fd96-4c34-931d-df2a31a00be6"}',NULL);
CREATE TABLE graph_nodes (
	id VARCHAR(36) NOT NULL, 
	type VARCHAR(16) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	name_key VARCHAR(120) NOT NULL, 
	aliases JSON NOT NULL, 
	description TEXT NOT NULL, 
	kind VARCHAR(16), 
	stage VARCHAR(16), 
	condition TEXT, 
	pages JSON NOT NULL, 
	evidence JSON, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "graph_nodes" VALUES('b09e6d9f-a2d2-4e3c-8453-67f6522e1845','direction','Reinforcement learning','reinforcement learning','[]','',NULL,NULL,NULL,'[]','null','codex','codex','2026-11-16T06:35:42.931Z','2026-11-16T06:35:42.931Z');
INSERT INTO "graph_nodes" VALUES('42372cc6-e190-4283-9ea3-2cfb23501fe2','technique','DAPO','dapo','[]','',NULL,NULL,NULL,'[]','null','codex','codex','2026-11-16T06:35:42.967Z','2026-11-16T06:35:42.967Z');
INSERT INTO "graph_nodes" VALUES('d778b45d-bfe9-4db0-941d-7a55f0a136f9','problem','Entropy collapse','entropy collapse','[]','',NULL,NULL,NULL,'[]','null','codex','codex','2026-11-16T06:35:43.004Z','2026-11-16T06:35:43.004Z');
INSERT INTO "graph_nodes" VALUES('447800b2-f6c0-4df5-8f03-fb7ccad5ece4','finding','Entropy falls early','entropy falls early','[]','',NULL,NULL,'GRPO on Qwen2.5-7B','[]','null','codex','codex','2026-11-16T06:35:43.040Z','2026-11-16T06:35:43.040Z');
INSERT INTO "graph_nodes" VALUES('f54c62ad-fd96-4c34-931d-df2a31a00be6','problem','Length bias','length bias','[]','',NULL,NULL,NULL,'[]','{"paper": "9a5fc0ed-83ee-4572-9c08-14497cb7dbd5", "location": null, "quote": null}','codex','codex','2026-11-16T06:35:43.273Z','2026-11-16T06:35:43.273Z');
CREATE TABLE graph_papers (
	id VARCHAR(36) NOT NULL, 
	title VARCHAR(300) NOT NULL, 
	title_key VARCHAR(300) NOT NULL, 
	authors JSON NOT NULL, 
	year INTEGER, 
	venue VARCHAR(300), 
	locations JSON NOT NULL, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "graph_papers" VALUES('9a5fc0ed-83ee-4572-9c08-14497cb7dbd5','DAPO','dapo','[]',NULL,NULL,'[]','codex','codex','2026-11-16T06:35:43.192Z','2026-11-16T06:35:43.192Z');
CREATE TABLE graph_relations (
	id VARCHAR(36) NOT NULL, 
	source VARCHAR(36) NOT NULL, 
	type VARCHAR(16) NOT NULL, 
	target VARCHAR(36) NOT NULL, 
	problem VARCHAR(36), 
	problem_key VARCHAR(36) NOT NULL, 
	condition TEXT, 
	evidence JSON, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (source, type, target, problem_key), 
	FOREIGN KEY(source) REFERENCES graph_nodes (id) ON DELETE CASCADE, 
	FOREIGN KEY(target) REFERENCES graph_nodes (id) ON DELETE CASCADE, 
	FOREIGN KEY(problem) REFERENCES graph_nodes (id) ON DELETE CASCADE
);
INSERT INTO "graph_relations" VALUES('786fb430-a097-4679-9817-ab9e394eee57','42372cc6-e190-4283-9ea3-2cfb23501fe2','belongs_to','b09e6d9f-a2d2-4e3c-8453-67f6522e1845',NULL,'',NULL,'null','codex','codex','2026-11-16T06:35:43.077Z','2026-11-16T06:35:43.077Z');
INSERT INTO "graph_relations" VALUES('fbf97fa9-f1dd-46a1-aa54-c658f768ffc3','42372cc6-e190-4283-9ea3-2cfb23501fe2','solves','d778b45d-bfe9-4db0-941d-7a55f0a136f9',NULL,'',NULL,'null','codex','codex','2026-11-16T06:35:43.115Z','2026-11-16T06:35:43.115Z');
INSERT INTO "graph_relations" VALUES('b2f81951-7b9d-4952-bba4-c745a362750d','447800b2-f6c0-4df5-8f03-fb7ccad5ece4','reveals','d778b45d-bfe9-4db0-941d-7a55f0a136f9',NULL,'',NULL,'null','codex','codex','2026-11-16T06:35:43.152Z','2026-11-16T06:35:43.152Z');
CREATE TABLE library_folders (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	path TEXT NOT NULL, 
	description TEXT NOT NULL, 
	excluded JSON NOT NULL, 
	included JSON NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name), 
	UNIQUE (path)
);
CREATE TABLE mcp_servers (
	resource_id VARCHAR(36) NOT NULL, 
	config JSON NOT NULL, 
	tested BOOLEAN NOT NULL, 
	last_test_at VARCHAR(32), 
	last_error JSON, 
	tools JSON NOT NULL, 
	icon JSON, 
	PRIMARY KEY (resource_id), 
	FOREIGN KEY(resource_id) REFERENCES resources (id) ON DELETE CASCADE
);
CREATE TABLE memory_details (
	seq INTEGER NOT NULL, 
	entry_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	"key" VARCHAR(200) NOT NULL, 
	data JSON NOT NULL, 
	PRIMARY KEY (seq), 
	FOREIGN KEY(entry_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);
INSERT INTO "memory_details" VALUES(1,'db89affc-2917-4c18-8f02-cc0003d36c82','version','quillmesh','{"kind": "version", "subject": "quillmesh", "version": "1.4.0"}');
CREATE TABLE memory_entries (
	seq INTEGER NOT NULL, 
	id VARCHAR(36) NOT NULL, 
	title VARCHAR(120) NOT NULL, 
	approach TEXT NOT NULL, 
	outcome TEXT NOT NULL, 
	scope VARCHAR(200) NOT NULL, 
	verified BOOLEAN NOT NULL, 
	tags JSON NOT NULL, 
	source_client VARCHAR(64), 
	pinned BOOLEAN NOT NULL, 
	suppressed BOOLEAN NOT NULL, 
	content_hash VARCHAR(64) NOT NULL, 
	version INTEGER NOT NULL, 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	search TEXT NOT NULL, 
	title_search TEXT NOT NULL, 
	superseded BOOLEAN DEFAULT '0' NOT NULL, 
	superseded_reason TEXT DEFAULT '' NOT NULL, 
	superseded_by VARCHAR(36), 
	updated_by VARCHAR(64), 
	last_used_at VARCHAR(32), 
	use_count INTEGER DEFAULT '0' NOT NULL, 
	PRIMARY KEY (seq), 
	UNIQUE (id), 
	UNIQUE (content_hash)
);
INSERT INTO "memory_entries" VALUES(1,'db89affc-2917-4c18-8f02-cc0003d36c82','Quillmesh local mode needs close','Call close() before reopening the directory.','No lock errors.','qdrant',1,'["superme"]','codex',0,0,'9f64481a3073c290da91815ccf3e3a5f5d135f29219f1590cd5632069a796327',1,'2026-11-16T06:35:42.742543Z','2026-11-16T06:35:42.742543Z','Quillmesh local mode needs close Call close() before reopening the directory. No lock errors. qdrant superme','Quillmesh local mode needs close',0,'',NULL,'codex',NULL,0);
INSERT INTO "memory_entries" VALUES(2,'e76a8094-88ef-4086-abbd-05326fb43992','Delete the Marblestack lock file','Remove the lock by hand.','','qdrant',0,'[]','codex',0,0,'ca22be0e2e7f66b6430a75052467a9a7cc410584aa10142d16cfbfa5258dab89',2,'2026-11-16T06:35:42.783478Z','2026-11-16T06:35:42.815945Z','Delete the Marblestack lock file Remove the lock by hand. qdrant','Delete the Marblestack lock file',1,'Merged into the close() entry','db89affc-2917-4c18-8f02-cc0003d36c82','claude-code',NULL,0);
INSERT INTO "memory_entries" VALUES(3,'d898d1d9-6132-49a8-b698-fe0b33ba9b90','Old Brindleway proxy settings','Set the proxy by hand.','','qdrant',0,'[]','user',0,1,'1e53781481009a00cd7d1094573197c2fe5ef128de36ff746cedc9afc0023cf9',2,'2026-11-16T06:35:42.830575Z','2026-11-16T06:35:42.842704Z','Old Brindleway proxy settings Set the proxy by hand. qdrant','Old Brindleway proxy settings',0,'',NULL,'user',NULL,0);
INSERT INTO "memory_entries" VALUES(4,'e18e73f9-ce13-4917-8fff-fac2ecbf30a6','Pin the Quillmesh client to one version','Keep one version in the lock.','','qdrant',0,'[]','user',1,0,'ebca706ab4dd605be8c7992e86b3dafc1bc45afeca2dcfed10c384f2b346b11a',2,'2026-11-16T06:35:42.854585Z','2026-11-16T06:35:42.867921Z','Pin the Quillmesh client to one version Keep one version in the lock. qdrant','Pin the Quillmesh client to one version',1,'Folded into the close() entry','db89affc-2917-4c18-8f02-cc0003d36c82','user',NULL,0);
PRAGMA writable_schema=ON;
INSERT INTO sqlite_master(type,name,tbl_name,rootpage,sql)VALUES('table','memory_fts','memory_fts',0,'CREATE VIRTUAL TABLE memory_fts USING fts5(title_search, search, content=''memory_entries'', content_rowid=''seq'', tokenize=''unicode61'')');
CREATE TABLE 'memory_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
INSERT INTO "memory_fts_config" VALUES('version',4);
CREATE TABLE 'memory_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
INSERT INTO "memory_fts_data" VALUES(1,X'041533');
INSERT INTO "memory_fts_data" VALUES(10,X'000000000107070007010101020101030101040101050101060101070101');
INSERT INTO "memory_fts_data" VALUES(137438953473,X'000000C107306265666F72650106010109010463616C6C010601010702046C6F7365010A060101060401096469726563746F7279010601010C01066572726F7273010601010F01056C6F63616C01080301010304016B010601010E01046D6F646501080401010401056E6565647301080501010502016F010601010D0106716472616E740106010110020875696C6C6D657368010802010102010972656F70656E696E67010601010A010773757065726D6501060101110103746865010601010B040D0B0D100D0D080C0D080D10100E');
INSERT INTO "memory_fts_data" VALUES(274877906945,X'0000007803306279020601010A010664656C657465020802010102010466696C65020806010106010468616E64020601010B01046C6F636B020A0501010506010B6D6172626C65737461636B0208040101040106716472616E74020601010C010672656D6F766502060101070103746865020A030101030704090E0C0B0D130D0D');
INSERT INTO "memory_fts_data" VALUES(412316860417,X'0000007803306279020701010A010664656C657465020902010102010466696C65020906010106010468616E64020701010B01046C6F636B020B0501010506010B6D6172626C65737461636B0209040101040106716472616E74020701010C010672656D6F766502070101070103746865020B030101030704090E0C0B0D130D0D');
INSERT INTO "memory_fts_data" VALUES(549755813889,X'000000700B306272696E646C657761790308030101030201790306010109010468616E64030601010A01036F6C64030802010102010570726F7879030A04010104060106716472616E74030601010B01037365740306010106040574696E6773030805010105010374686503060101070412080B0B0E0D0A0D');
INSERT INTO "memory_fts_data" VALUES(687194767361,X'000000700B306272696E646C657761790309030101030201790307010109010468616E64030701010A01036F6C64030902010102010570726F7879030B04010104060106716472616E74030701010B01037365740307010106040574696E6773030905010105010374686503070101070412080B0B0E0D0A0D');
INSERT INTO "memory_fts_data" VALUES(824633720833,X'0000008A0730636C69656E740408050101050102696E040601010C01046B656570040601010901046C6F636B040601010E01036F6E65040A0701010705010370696E0408020101020106716472616E74040601010F020875696C6C6D6573680408040101040103746865040A030101030C02016F040806010106010776657273696F6E040A0801010805040E090B0B0C0B0D100C09');
INSERT INTO "memory_fts_data" VALUES(962072674305,X'0000008A0730636C69656E740409050101050102696E040701010C01046B656570040701010901046C6F636B040701010E01036F6E65040B0701010705010370696E0409020101020106716472616E74040701010F020875696C6C6D6573680409040101040103746865040B030101030C02016F040906010106010776657273696F6E040B0801010805040E090B0B0C0B0D100C09');
CREATE TABLE 'memory_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
INSERT INTO "memory_fts_docsize" VALUES(1,X'0510');
INSERT INTO "memory_fts_docsize" VALUES(2,X'050B');
INSERT INTO "memory_fts_docsize" VALUES(3,X'040A');
INSERT INTO "memory_fts_docsize" VALUES(4,X'070E');
CREATE TABLE 'memory_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
INSERT INTO "memory_fts_idx" VALUES(1,X'',2);
INSERT INTO "memory_fts_idx" VALUES(2,X'',2);
INSERT INTO "memory_fts_idx" VALUES(3,X'',2);
INSERT INTO "memory_fts_idx" VALUES(4,X'',2);
INSERT INTO "memory_fts_idx" VALUES(5,X'',2);
INSERT INTO "memory_fts_idx" VALUES(6,X'',2);
INSERT INTO "memory_fts_idx" VALUES(7,X'',2);
CREATE TABLE memory_history (
	seq INTEGER NOT NULL, 
	entry_id VARCHAR(36) NOT NULL, 
	version INTEGER NOT NULL, 
	snapshot JSON NOT NULL, 
	changed_by VARCHAR(64), 
	changed_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (seq), 
	FOREIGN KEY(entry_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);
INSERT INTO "memory_history" VALUES(1,'e76a8094-88ef-4086-abbd-05326fb43992',1,'{"title": "Delete the Marblestack lock file", "approach": "Remove the lock by hand.", "outcome": "", "scope": "qdrant", "tags": [], "verified": false, "pinned": false, "suppressed": false, "superseded": false, "superseded_reason": "", "superseded_by": null, "details": []}','codex','2026-11-16T06:35:42.783478Z');
INSERT INTO "memory_history" VALUES(2,'d898d1d9-6132-49a8-b698-fe0b33ba9b90',1,'{"title": "Old Brindleway proxy settings", "approach": "Set the proxy by hand.", "outcome": "", "scope": "qdrant", "tags": [], "verified": false, "pinned": false, "suppressed": false, "superseded": false, "superseded_reason": "", "superseded_by": null, "details": []}','user','2026-11-16T06:35:42.830575Z');
INSERT INTO "memory_history" VALUES(3,'e18e73f9-ce13-4917-8fff-fac2ecbf30a6',1,'{"title": "Pin the Quillmesh client to one version", "approach": "Keep one version in the lock.", "outcome": "", "scope": "qdrant", "tags": [], "verified": false, "pinned": false, "suppressed": false, "superseded": false, "superseded_reason": "", "superseded_by": null, "details": []}','user','2026-11-16T06:35:42.854585Z');
CREATE TABLE memory_index_state (
	entry_id VARCHAR(36) NOT NULL, 
	layer VARCHAR(16) NOT NULL, 
	content_hash VARCHAR(64) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	attempts INTEGER NOT NULL, 
	error VARCHAR(200), 
	PRIMARY KEY (entry_id, layer), 
	FOREIGN KEY(entry_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);
CREATE TABLE memory_retrieval (
	id INTEGER NOT NULL, 
	config JSON NOT NULL, 
	version INTEGER NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "memory_retrieval" VALUES(1,'{"semantic": {"enabled": false, "embedding": null, "rerank": null, "dimension": null, "key": null, "last_error": null}, "ranking": {"keyword_weight": 1.0, "semantic_weight": 0.6, "min_similarity": 0.1, "duplicate_threshold": 0.57, "recency_weight": 0.3, "half_life_days": 90, "top_k": 5}}',1);
CREATE TABLE memory_topic_entries (
	topic_id VARCHAR(36) NOT NULL, 
	entry_id VARCHAR(36) NOT NULL, 
	added_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (topic_id, entry_id), 
	FOREIGN KEY(topic_id) REFERENCES memory_topics (id) ON DELETE CASCADE, 
	FOREIGN KEY(entry_id) REFERENCES memory_entries (id) ON DELETE CASCADE
);
INSERT INTO "memory_topic_entries" VALUES('55dfd3dd-a567-41e7-a7d3-b83d9c74ab65','db89affc-2917-4c18-8f02-cc0003d36c82','2026-11-16T06:35:42.893699Z');
INSERT INTO "memory_topic_entries" VALUES('55dfd3dd-a567-41e7-a7d3-b83d9c74ab65','e76a8094-88ef-4086-abbd-05326fb43992','2026-11-16T06:35:42.893699Z');
CREATE TABLE memory_topics (
	id VARCHAR(36) NOT NULL, 
	title VARCHAR(80) NOT NULL, 
	title_key VARCHAR(80) NOT NULL, 
	description VARCHAR(200) NOT NULL, 
	summary TEXT NOT NULL, 
	version INTEGER NOT NULL, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (title_key)
);
INSERT INTO "memory_topics" VALUES('55dfd3dd-a567-41e7-a7d3-b83d9c74ab65','Local stores','local stores','How local stores behave.','',1,'codex','codex','2026-11-16T06:35:42.893699Z','2026-11-16T06:35:42.893699Z');
CREATE TABLE resources (
	id VARCHAR(36) NOT NULL, 
	type VARCHAR(8) NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	description TEXT NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	capabilities JSON NOT NULL, 
	credential_ref VARCHAR(128), 
	version INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT resource_type CHECK (type IN ('mcp', 'skill', 'api', 'tool')), 
	CONSTRAINT positive_version CHECK (version >= 1), 
	CONSTRAINT boolean_enabled CHECK (enabled IN (0, 1)), 
	CONSTRAINT unconfigured_status CHECK (status = 'unconfigured'), 
	CONSTRAINT name_length CHECK (length(name) BETWEEN 1 AND 80), 
	CONSTRAINT description_length CHECK (length(description) <= 500)
);
CREATE TABLE skills (
	resource_id VARCHAR(36) NOT NULL, 
	skill_name VARCHAR(64) NOT NULL, 
	source_path TEXT NOT NULL, 
	frontmatter JSON NOT NULL, 
	file_count INTEGER NOT NULL, 
	byte_count INTEGER NOT NULL, 
	imported_at VARCHAR(32) NOT NULL, 
	icon JSON, 
	collection TEXT, 
	origin TEXT, 
	"commit" VARCHAR(40), 
	PRIMARY KEY (resource_id), 
	FOREIGN KEY(resource_id) REFERENCES resources (id) ON DELETE CASCADE, 
	UNIQUE (skill_name)
);
CREATE TABLE tools (
	resource_id VARCHAR(36) NOT NULL, 
	config JSON NOT NULL, 
	tested BOOLEAN NOT NULL, 
	last_test_at VARCHAR(32), 
	last_error JSON, 
	tool JSON, 
	PRIMARY KEY (resource_id), 
	FOREIGN KEY(resource_id) REFERENCES resources (id) ON DELETE CASCADE
);
CREATE TRIGGER memory_ai AFTER INSERT ON memory_entries BEGIN INSERT INTO memory_fts(rowid, title_search, search) VALUES (new.seq, new.title_search, new.search); END;
CREATE TRIGGER memory_ad AFTER DELETE ON memory_entries BEGIN INSERT INTO memory_fts(memory_fts, rowid, title_search, search) VALUES ('delete', old.seq, old.title_search, old.search); END;
CREATE TRIGGER memory_au AFTER UPDATE OF title_search, search ON memory_entries BEGIN INSERT INTO memory_fts(memory_fts, rowid, title_search, search) VALUES ('delete', old.seq, old.title_search, old.search); INSERT INTO memory_fts(rowid, title_search, search) VALUES (new.seq, new.title_search, new.search); END;
CREATE INDEX ix_memory_history_entry_id ON memory_history (entry_id);
CREATE INDEX ix_memory_details_entry_id ON memory_details (entry_id);
CREATE INDEX ix_memory_topic_entries_entry_id ON memory_topic_entries (entry_id);
PRAGMA writable_schema=OFF;
COMMIT;
PRAGMA user_version=17;
