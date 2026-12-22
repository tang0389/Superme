BEGIN TRANSACTION;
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
INSERT INTO "resources" VALUES('35798cf5-cf6a-446f-b116-4abd609297e9','tool','Old tool','preserve v1 tool',1,'[]',NULL,1,'unconfigured','2026-10-27T03:48:04.936869Z','2026-10-27T03:48:04.936869Z');
INSERT INTO "resources" VALUES('a34d6f4f-392c-4c1e-acb6-7b0f3084778d','api','Old model','',0,'["embed"]','fixture.reference',1,'unconfigured','2026-10-27T03:48:04.945040Z','2026-10-27T03:48:04.945040Z');
INSERT INTO "resources" VALUES('3cfe84e2-d871-4f9e-b55a-2f18a3e2e3ac','mcp','Unconfigured MCP','',0,'[]',NULL,1,'unconfigured','2026-10-27T03:48:04.952647Z','2026-10-27T03:48:04.952647Z');
COMMIT;
PRAGMA user_version=1;
