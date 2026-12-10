BEGIN;

SELECT pg_advisory_xact_lock(2026120507);

WITH demo(name, subject) AS (
    VALUES ('Alice', '87926e43-54e6-41f5-8403-011fe94dfcc1'),
           ('Bob',   '87926e43-54e6-41f5-8403-011fe94dfcc2'),
           ('Admin', '87926e43-54e6-41f5-8403-011fe94dfcc3')
)
INSERT INTO principals (id, issuer, subject, display_name, is_admin)
SELECT subject::uuid, 'http://localhost:8080/idp/realms/codemode', subject, name,
       name = 'Admin' AND NOT EXISTS (
           SELECT 1 FROM principals WHERE is_admin AND suspended_at IS NULL
       )
FROM demo
ON CONFLICT (issuer, subject) DO NOTHING;

UPDATE principals
SET is_admin = true
WHERE issuer = 'http://localhost:8080/idp/realms/codemode'
  AND subject = '87926e43-54e6-41f5-8403-011fe94dfcc3'
  AND suspended_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM principals WHERE is_admin AND suspended_at IS NULL);

INSERT INTO trusted_identities (issuer, subject, principal_id)
SELECT 'demo-source', subject, id FROM principals
WHERE issuer = 'http://localhost:8080/idp/realms/codemode'
ON CONFLICT (issuer, subject) DO NOTHING;

COMMIT;
