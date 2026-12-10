CREATE ROLE codemode_owner LOGIN PASSWORD 'demo-owner';
CREATE ROLE codemode_portal LOGIN PASSWORD 'demo-portal';
CREATE ROLE codemode_mcp LOGIN PASSWORD 'demo-mcp';
ALTER DATABASE codemode OWNER TO codemode_owner;
REVOKE ALL ON DATABASE codemode FROM PUBLIC;
GRANT CONNECT ON DATABASE codemode TO codemode_portal, codemode_mcp;
