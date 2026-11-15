-- Schema 16 (HEAD 443d1e2, git archive HEAD src) after: one memory entry with a version detail, topic "Local stores" citing it, folder Docs {description Old shelf, excluded [private]}; iterdump without the rows read back from the external-content FTS table (its shadow tables hold the index), @LIB@ = folder path.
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
CREATE TABLE credentials (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	created_at VARCHAR(32) NOT NULL, 
	updated_at VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT credential_name_length CHECK (length(name) BETWEEN 1 AND 80)
);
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
INSERT INTO "library_folders" VALUES('9ec02428-ed12-42cc-9414-60b7c6ef137a','Docs','@LIB@','Old shelf','["private"]','[]',2,'2026-11-14T18:00:26.010679Z','2026-11-14T18:00:26.024636Z');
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
INSERT INTO "memory_details" VALUES(1,'4b2b718c-afa2-41fe-8e73-6b40a518098f','version','quillmesh','{"kind": "version", "subject": "quillmesh", "version": "1.4.0"}');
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
INSERT INTO "memory_entries" VALUES(1,'4b2b718c-afa2-41fe-8e73-6b40a518098f','Quillmesh local mode needs close','Close the client before reopening.','The lock is released.','qdrant',0,'[]','user',0,0,'7bdd4bab140836457faaebe3ce33c7d0b7006885bf740076330615b97f7be277',1,'2026-11-14T18:00:25.982946Z','2026-11-14T18:00:25.982946Z','Quillmesh local mode needs close Close the client before reopening. The lock is released. qdrant','Quillmesh local mode needs close',0,'',NULL,'user',NULL,0);
PRAGMA writable_schema=ON;
INSERT INTO sqlite_master(type,name,tbl_name,rootpage,sql)VALUES('table','memory_fts','memory_fts',0,'CREATE VIRTUAL TABLE memory_fts USING fts5(title_search, search, content=''memory_entries'', content_rowid=''seq'', tokenize=''unicode61'')');
CREATE TABLE 'memory_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
INSERT INTO "memory_fts_config" VALUES('version',4);
CREATE TABLE 'memory_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
INSERT INTO "memory_fts_data" VALUES(1,X'01050F');
INSERT INTO "memory_fts_data" VALUES(10,X'000000000101010001010101');
INSERT INTO "memory_fts_data" VALUES(137438953473,X'000000A607306265666F7265010601010A0106636C69656E74010601010903036F7365010A060101060301026973010601010E01056C6F63616C01080301010304016B010601010D01046D6F646501080401010401056E656564730108050101050106716472616E740106010110020875696C6C6D657368010802010102010872656C6561736564010601010F03076F70656E696E67010601010B0103746865010801010806040D0D0C090D080C0D0D100F0E');
CREATE TABLE 'memory_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
INSERT INTO "memory_fts_docsize" VALUES(1,X'050F');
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
INSERT INTO "memory_topic_entries" VALUES('193db96d-e135-4101-b208-1c6c412977e9','4b2b718c-afa2-41fe-8e73-6b40a518098f','2026-11-14T18:00:26.005168Z');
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
INSERT INTO "memory_topics" VALUES('193db96d-e135-4101-b208-1c6c412977e9','Local stores','local stores','How local stores behave.','',2,'user','user','2026-11-14T18:00:25.996404Z','2026-11-14T18:00:26.005168Z');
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
PRAGMA user_version=16;
