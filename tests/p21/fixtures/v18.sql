-- Schema 18 (HEAD 93640e9, v0.29.0, git archive HEAD src) after: folder Wiki (@LIB@ = folder path; rl/dapo.md is p19 DAPO_MD, papers/dapo.pdf p19 PDF_PAGES), one memory entry; graph written by codex: direction Policy optimization, techniques GRPO, DAPO (both belong to it) and DAPO-Math-17K (a dataset recorded as a technique), paper DAPO (arxiv 2503.14476, papers/dapo.pdf p. 1) proposed by DAPO, problem Entropy collapse cited to the paper, DAPO based_on GRPO and uses DAPO-Math-17K cited to the paper, DAPO solves Entropy collapse quoting rl/dapo.md #Clip-Higher; iterdump without the rows read back from the external-content FTS table.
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
INSERT INTO "clients" VALUES('codex','0.1','2026-11-17T03:47:47.890404Z','2026-11-17T03:47:48.321963Z',12,1);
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
INSERT INTO "graph_attachments" VALUES('d9076414-0fe4-4815-8c9d-cbe86866009e','d5becc73-1375-437e-9074-242747498d53','17d38de4-ce3d-4b22-a929-a0f3995676b4','proposes','codex','codex','2026-11-17T03:47:48.071Z','2026-11-17T03:47:48.071Z');
CREATE TABLE graph_identifiers (
	scheme VARCHAR(8) NOT NULL, 
	value VARCHAR(300) NOT NULL, 
	paper_id VARCHAR(36) NOT NULL, 
	PRIMARY KEY (scheme, value), 
	FOREIGN KEY(paper_id) REFERENCES graph_papers (id) ON DELETE CASCADE
);
INSERT INTO "graph_identifiers" VALUES('arxiv','2503.14476','d5becc73-1375-437e-9074-242747498d53');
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
INSERT INTO "graph_log" VALUES(1,'2026-11-17T03:47:47.918Z','codex','create','node','de698659-8921-4258-b246-eaa786866ac9','null','{"type": "direction", "name": "Policy optimization", "name_key": "policy optimization", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:47.917Z", "created_by": "codex", "created_at": "2026-11-17T03:47:47.917Z", "id": "de698659-8921-4258-b246-eaa786866ac9"}',NULL);
INSERT INTO "graph_log" VALUES(2,'2026-11-17T03:47:47.958Z','codex','create','node','a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d','null','{"type": "technique", "name": "GRPO", "name_key": "grpo", "aliases": [], "description": "", "kind": "method", "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:47.957Z", "created_by": "codex", "created_at": "2026-11-17T03:47:47.957Z", "id": "a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d"}',NULL);
INSERT INTO "graph_log" VALUES(3,'2026-11-17T03:47:47.994Z','codex','create','node','17d38de4-ce3d-4b22-a929-a0f3995676b4','null','{"type": "technique", "name": "DAPO", "name_key": "dapo", "aliases": [], "description": "", "kind": "method", "stage": "post_training", "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:47.993Z", "created_by": "codex", "created_at": "2026-11-17T03:47:47.993Z", "id": "17d38de4-ce3d-4b22-a929-a0f3995676b4"}',NULL);
INSERT INTO "graph_log" VALUES(4,'2026-11-17T03:47:48.032Z','codex','create','node','a43deedf-3cf9-4eac-9a0c-1c1339dfa973','null','{"type": "technique", "name": "DAPO-Math-17K", "name_key": "dapo-math-17k", "aliases": [], "description": "A dataset recorded as a technique before P21.", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.032Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.032Z", "id": "a43deedf-3cf9-4eac-9a0c-1c1339dfa973"}',NULL);
INSERT INTO "graph_log" VALUES(5,'2026-11-17T03:47:48.072Z','codex','create','paper','d5becc73-1375-437e-9074-242747498d53','null','{"title": "DAPO: An Open-Source LLM RL System at Scale", "title_key": "dapo: an open-source llm rl system at scale", "authors": [], "year": null, "venue": null, "locations": [{"folder": "Wiki", "path": "papers/dapo.pdf", "pages": "1", "folder_id": "a167d44e-3463-41c4-8050-73931118f88a", "sha256": "5dde0bc46a4bec554fc9c9fced32d20165272a0806d7209d7352ea5f158a4498", "size": 1382, "mtime": 1794887267517364042}], "id": "d5becc73-1375-437e-9074-242747498d53", "identifiers": [{"type": "arxiv", "value": "2503.14476"}]}',NULL);
INSERT INTO "graph_log" VALUES(6,'2026-11-17T03:47:48.072Z','codex','create','attachment','d9076414-0fe4-4815-8c9d-cbe86866009e','null','{"paper_id": "d5becc73-1375-437e-9074-242747498d53", "node_id": "17d38de4-ce3d-4b22-a929-a0f3995676b4", "role": "proposes", "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.071Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.071Z", "id": "d9076414-0fe4-4815-8c9d-cbe86866009e"}',NULL);
INSERT INTO "graph_log" VALUES(7,'2026-11-17T03:47:48.108Z','codex','create','node','7035e31c-c7d6-4d93-a34c-ba62ae1e236a','null','{"type": "problem", "name": "Entropy collapse", "name_key": "entropy collapse", "aliases": [], "description": "", "kind": null, "stage": null, "condition": null, "pages": [], "evidence": {"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.107Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.107Z", "id": "7035e31c-c7d6-4d93-a34c-ba62ae1e236a"}',NULL);
INSERT INTO "graph_log" VALUES(8,'2026-11-17T03:47:48.146Z','codex','create','relation','ab18e5e1-2956-4f07-9f4d-c2fd3dfdb9bf','null','{"source": "a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d", "type": "belongs_to", "target": "de698659-8921-4258-b246-eaa786866ac9", "problem": null, "problem_key": "", "condition": null, "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.145Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.145Z", "id": "ab18e5e1-2956-4f07-9f4d-c2fd3dfdb9bf"}',NULL);
INSERT INTO "graph_log" VALUES(9,'2026-11-17T03:47:48.187Z','codex','create','relation','b06141b1-9e79-4e9f-a811-64299cd45cd8','null','{"source": "17d38de4-ce3d-4b22-a929-a0f3995676b4", "type": "belongs_to", "target": "de698659-8921-4258-b246-eaa786866ac9", "problem": null, "problem_key": "", "condition": null, "evidence": null, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.187Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.187Z", "id": "b06141b1-9e79-4e9f-a811-64299cd45cd8"}',NULL);
INSERT INTO "graph_log" VALUES(10,'2026-11-17T03:47:48.226Z','codex','create','relation','3c878299-6861-4eb1-b6db-11344c9d15e0','null','{"source": "17d38de4-ce3d-4b22-a929-a0f3995676b4", "type": "based_on", "target": "a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d", "problem": null, "problem_key": "", "condition": null, "evidence": {"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.226Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.226Z", "id": "3c878299-6861-4eb1-b6db-11344c9d15e0"}',NULL);
INSERT INTO "graph_log" VALUES(11,'2026-11-17T03:47:48.267Z','codex','create','relation','92a12d28-9efb-4332-9ce0-aa4922c461c8','null','{"source": "17d38de4-ce3d-4b22-a929-a0f3995676b4", "type": "uses", "target": "a43deedf-3cf9-4eac-9a0c-1c1339dfa973", "problem": null, "problem_key": "", "condition": null, "evidence": {"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.266Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.266Z", "id": "92a12d28-9efb-4332-9ce0-aa4922c461c8"}',NULL);
INSERT INTO "graph_log" VALUES(12,'2026-11-17T03:47:48.311Z','codex','create','relation','3c5f349b-1a2d-469c-a00e-fc51a2f8bb96','null','{"source": "17d38de4-ce3d-4b22-a929-a0f3995676b4", "type": "solves", "target": "7035e31c-c7d6-4d93-a34c-ba62ae1e236a", "problem": null, "problem_key": "", "condition": null, "evidence": {"paper": null, "location": {"folder": "Wiki", "path": "rl/dapo.md", "anchor": "Clip-Higher", "folder_id": "a167d44e-3463-41c4-8050-73931118f88a", "sha256": "2f61659bd42e24f5841ceff90b040496874c679421a21c6fd4645dd132aceb4d", "size": 283, "mtime": 1794887267517182921}, "quote": "the policy does not collapse into low entropy, which keeps exploration alive"}, "updated_by": "codex", "updated_at": "2026-11-17T03:47:48.310Z", "created_by": "codex", "created_at": "2026-11-17T03:47:48.310Z", "id": "3c5f349b-1a2d-469c-a00e-fc51a2f8bb96"}',NULL);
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
INSERT INTO "graph_nodes" VALUES('de698659-8921-4258-b246-eaa786866ac9','direction','Policy optimization','policy optimization','[]','',NULL,NULL,NULL,'[]','null','codex','codex','2026-11-17T03:47:47.917Z','2026-11-17T03:47:47.917Z');
INSERT INTO "graph_nodes" VALUES('a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d','technique','GRPO','grpo','[]','','method',NULL,NULL,'[]','null','codex','codex','2026-11-17T03:47:47.957Z','2026-11-17T03:47:47.957Z');
INSERT INTO "graph_nodes" VALUES('17d38de4-ce3d-4b22-a929-a0f3995676b4','technique','DAPO','dapo','[]','','method','post_training',NULL,'[]','null','codex','codex','2026-11-17T03:47:47.993Z','2026-11-17T03:47:47.993Z');
INSERT INTO "graph_nodes" VALUES('a43deedf-3cf9-4eac-9a0c-1c1339dfa973','technique','DAPO-Math-17K','dapo-math-17k','[]','A dataset recorded as a technique before P21.',NULL,NULL,NULL,'[]','null','codex','codex','2026-11-17T03:47:48.032Z','2026-11-17T03:47:48.032Z');
INSERT INTO "graph_nodes" VALUES('7035e31c-c7d6-4d93-a34c-ba62ae1e236a','problem','Entropy collapse','entropy collapse','[]','',NULL,NULL,NULL,'[]','{"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}','codex','codex','2026-11-17T03:47:48.107Z','2026-11-17T03:47:48.107Z');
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
INSERT INTO "graph_papers" VALUES('d5becc73-1375-437e-9074-242747498d53','DAPO: An Open-Source LLM RL System at Scale','dapo: an open-source llm rl system at scale','[]',NULL,NULL,'[{"folder": "Wiki", "path": "papers/dapo.pdf", "pages": "1", "folder_id": "a167d44e-3463-41c4-8050-73931118f88a", "sha256": "5dde0bc46a4bec554fc9c9fced32d20165272a0806d7209d7352ea5f158a4498", "size": 1382, "mtime": 1794887267517364042}]','codex','codex','2026-11-17T03:47:48.070Z','2026-11-17T03:47:48.070Z');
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
INSERT INTO "graph_relations" VALUES('ab18e5e1-2956-4f07-9f4d-c2fd3dfdb9bf','a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d','belongs_to','de698659-8921-4258-b246-eaa786866ac9',NULL,'',NULL,'null','codex','codex','2026-11-17T03:47:48.145Z','2026-11-17T03:47:48.145Z');
INSERT INTO "graph_relations" VALUES('b06141b1-9e79-4e9f-a811-64299cd45cd8','17d38de4-ce3d-4b22-a929-a0f3995676b4','belongs_to','de698659-8921-4258-b246-eaa786866ac9',NULL,'',NULL,'null','codex','codex','2026-11-17T03:47:48.187Z','2026-11-17T03:47:48.187Z');
INSERT INTO "graph_relations" VALUES('3c878299-6861-4eb1-b6db-11344c9d15e0','17d38de4-ce3d-4b22-a929-a0f3995676b4','based_on','a78e6d6f-0a6c-49ab-b6db-8feb92f5f81d',NULL,'',NULL,'{"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}','codex','codex','2026-11-17T03:47:48.226Z','2026-11-17T03:47:48.226Z');
INSERT INTO "graph_relations" VALUES('92a12d28-9efb-4332-9ce0-aa4922c461c8','17d38de4-ce3d-4b22-a929-a0f3995676b4','uses','a43deedf-3cf9-4eac-9a0c-1c1339dfa973',NULL,'',NULL,'{"paper": "d5becc73-1375-437e-9074-242747498d53", "location": null, "quote": null}','codex','codex','2026-11-17T03:47:48.266Z','2026-11-17T03:47:48.266Z');
INSERT INTO "graph_relations" VALUES('3c5f349b-1a2d-469c-a00e-fc51a2f8bb96','17d38de4-ce3d-4b22-a929-a0f3995676b4','solves','7035e31c-c7d6-4d93-a34c-ba62ae1e236a',NULL,'',NULL,'{"paper": null, "location": {"folder": "Wiki", "path": "rl/dapo.md", "anchor": "Clip-Higher", "folder_id": "a167d44e-3463-41c4-8050-73931118f88a", "sha256": "2f61659bd42e24f5841ceff90b040496874c679421a21c6fd4645dd132aceb4d", "size": 283, "mtime": 1794887267517182921}, "quote": "the policy does not collapse into low entropy, which keeps exploration alive"}','codex','codex','2026-11-17T03:47:48.310Z','2026-11-17T03:47:48.310Z');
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
INSERT INTO "library_folders" VALUES('a167d44e-3463-41c4-8050-73931118f88a','Wiki','@LIB@','Wiki notes','[]','[]',1,'2026-11-17T03:47:47.833089Z','2026-11-17T03:47:47.833089Z');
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
	updated_by VARCHAR(64), 
	last_used_at VARCHAR(32), 
	use_count INTEGER DEFAULT '0' NOT NULL, 
	PRIMARY KEY (seq), 
	UNIQUE (id), 
	UNIQUE (content_hash)
);
INSERT INTO "memory_entries" VALUES(1,'4649f73c-da95-4fc2-971b-ea152a2be57a','Quillmesh local mode needs close','Call close() before reopening.','No lock errors.','p21',0,'[]','user',0,0,'df08ce93fd2dc3a954f0b8def4d31776dd7eee69f1e02db33c1b8213f564d127',1,'2026-11-17T03:47:47.846849Z','2026-11-17T03:47:47.846849Z','Quillmesh local mode needs close Call close() before reopening. No lock errors. p21','Quillmesh local mode needs close','user',NULL,0);
PRAGMA writable_schema=ON;
INSERT INTO sqlite_master(type,name,tbl_name,rootpage,sql)VALUES('table','memory_fts','memory_fts',0,'CREATE VIRTUAL TABLE memory_fts USING fts5(title_search, search, content=''memory_entries'', content_rowid=''seq'', tokenize=''unicode61'')');
CREATE TABLE 'memory_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
INSERT INTO "memory_fts_config" VALUES('version',4);
CREATE TABLE 'memory_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
INSERT INTO "memory_fts_data" VALUES(1,X'01050D');
INSERT INTO "memory_fts_data" VALUES(10,X'000000000101010001010101');
INSERT INTO "memory_fts_data" VALUES(137438953473,X'0000009707306265666F72650106010109010463616C6C010601010702046C6F7365010A060101060401066572726F7273010601010D01056C6F63616C01080301010304016B010601010C01046D6F646501080401010401056E6565647301080501010502016F010601010B0103703231010601010E01097175696C6C6D657368010802010102010972656F70656E696E67010601010A040D0B0D0D0D080C0D080A11');
CREATE TABLE 'memory_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
INSERT INTO "memory_fts_docsize" VALUES(1,X'050D');
CREATE TABLE 'memory_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
INSERT INTO "memory_fts_idx" VALUES(1,X'',2);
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
PRAGMA user_version=18;
