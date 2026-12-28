//! The tables of the identity store on a server, as a file has them after all
//! its upgrades. Steps are only ever added.
//!
//! A time in seconds is `double precision` where SQLite has `REAL`. Every text
//! compares by its bytes, as in SQLite, but an address, which ignores case.
//! `rowid` is there for the statements that name it.

pub(super) const STEPS: &[&str] = &["
    CREATE TABLE users (
        id bigint PRIMARY KEY,
        subject text COLLATE \"C\" NOT NULL UNIQUE,
        address citext NOT NULL UNIQUE,
        password_hash text COLLATE \"C\" NOT NULL,
        name text COLLATE \"C\" NOT NULL DEFAULT '',
        facts text COLLATE \"C\" NOT NULL DEFAULT '{}',
        created_at bigint,
        updated_at bigint,
        verified_at bigint
    );
    CREATE INDEX users_old_hash ON users (password_hash)
        WHERE substr(password_hash,1,31)<>'$argon2id$v=19$m=19456,t=2,p=1$' AND password_hash<>'!';
    CREATE TABLE sessions (
        digest text COLLATE \"C\" PRIMARY KEY,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        expires_at double precision NOT NULL,
        rowid bigint GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX sessions_expiry ON sessions (expires_at);
    CREATE INDEX sessions_user ON sessions (user_id);
    CREATE TABLE browsers (
        digest text COLLATE \"C\" PRIMARY KEY,
        user_id bigint REFERENCES users (id) ON DELETE CASCADE,
        expires_at double precision NOT NULL,
        idle_seconds bigint,
        seen_at double precision,
        auth_at double precision,
        method text COLLATE \"C\" NOT NULL DEFAULT 'password',
        sid bigint UNIQUE,
        passkey_at double precision,
        rowid bigint GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX browser_expiry ON browsers (expires_at);
    CREATE INDEX browser_user ON browsers (user_id);
    CREATE TABLE password_resets (
        user_id bigint PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
        digest text COLLATE \"C\" NOT NULL UNIQUE,
        expires_at bigint NOT NULL
    );
    CREATE INDEX reset_expiry ON password_resets (expires_at);
    CREATE TABLE auth_attempts (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        digest text COLLATE \"C\" NOT NULL,
        expires_at double precision NOT NULL
    );
    CREATE INDEX attempt_expiry ON auth_attempts (expires_at);
    CREATE INDEX attempt_key ON auth_attempts (digest, expires_at);
    CREATE TABLE codes (
        digest text COLLATE \"C\" PRIMARY KEY,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        purpose text COLLATE \"C\" NOT NULL,
        address text COLLATE \"C\" NOT NULL,
        bound text COLLATE \"C\" NOT NULL,
        created_at bigint NOT NULL,
        expires_at bigint NOT NULL,
        UNIQUE (user_id, purpose, bound)
    );
    CREATE INDEX code_expiry ON codes (expires_at);
    CREATE TABLE settings (
        name text COLLATE \"C\" PRIMARY KEY,
        value text COLLATE \"C\" NOT NULL
    );
    CREATE TABLE session_values (
        sid bigint NOT NULL REFERENCES browsers (sid) ON DELETE CASCADE,
        key text COLLATE \"C\" NOT NULL,
        value text COLLATE \"C\" NOT NULL,
        flash boolean NOT NULL,
        PRIMARY KEY (sid, key)
    );
    CREATE TABLE spent_guests (
        digest text COLLATE \"C\" PRIMARY KEY,
        expires_at bigint NOT NULL,
        rowid bigint GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX spent_expiry ON spent_guests (expires_at);
    CREATE TABLE tokens (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        digest text COLLATE \"C\" NOT NULL UNIQUE,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        name text COLLATE \"C\" NOT NULL,
        abilities text COLLATE \"C\" NOT NULL DEFAULT '*',
        created_at bigint NOT NULL,
        last_used_at bigint,
        expires_at bigint
    );
    CREATE INDEX token_user ON tokens (user_id);
    CREATE TABLE deleted_accounts (
        position bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        subject text COLLATE \"C\" NOT NULL,
        deleted_at bigint NOT NULL
    );
    CREATE TABLE passkeys (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        credential text COLLATE \"C\" NOT NULL UNIQUE,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        key bytea NOT NULL,
        counter bigint NOT NULL,
        eligible boolean NOT NULL,
        backed_up boolean NOT NULL,
        name text COLLATE \"C\" NOT NULL,
        created_at bigint NOT NULL,
        last_used_at bigint
    );
    CREATE INDEX passkey_user ON passkeys (user_id);
    CREATE TABLE spent_challenges (
        digest text COLLATE \"C\" PRIMARY KEY,
        expires_at bigint NOT NULL,
        rowid bigint GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX challenge_expiry ON spent_challenges (expires_at);
    CREATE TABLE passkey_recoveries (
        user_id bigint PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
        digest text COLLATE \"C\" NOT NULL UNIQUE,
        stop text COLLATE \"C\" NOT NULL UNIQUE,
        bound text COLLATE \"C\" NOT NULL,
        created_at bigint NOT NULL,
        opens_at bigint NOT NULL,
        expires_at bigint NOT NULL
    );
    CREATE INDEX recovery_expiry ON passkey_recoveries (expires_at);
    CREATE TABLE oidc_logins (
        digest text COLLATE \"C\" PRIMARY KEY,
        state text COLLATE \"C\" NOT NULL,
        nonce text COLLATE \"C\" NOT NULL,
        verifier text COLLATE \"C\" NOT NULL,
        return_to text COLLATE \"C\" NOT NULL,
        expires_at bigint NOT NULL,
        prompt text COLLATE \"C\" NOT NULL DEFAULT '',
        max_age bigint,
        started bigint,
        rowid bigint GENERATED ALWAYS AS IDENTITY
    );
    CREATE INDEX oidc_login_expiry ON oidc_logins (expires_at);
    CREATE TABLE oidc_sessions (
        digest text COLLATE \"C\" PRIMARY KEY,
        client text COLLATE \"C\" NOT NULL,
        issuer text COLLATE \"C\" NOT NULL,
        subject text COLLATE \"C\" NOT NULL,
        name text COLLATE \"C\" NOT NULL,
        email text COLLATE \"C\" NOT NULL,
        expires_at bigint NOT NULL,
        claims text COLLATE \"C\" NOT NULL DEFAULT '{}'
    );
    CREATE INDEX oidc_session_subject ON oidc_sessions (issuer, subject);
    CREATE INDEX oidc_session_expiry ON oidc_sessions (expires_at);
    CREATE TABLE oidc_purged (
        client text COLLATE \"C\" NOT NULL,
        issuer text COLLATE \"C\" NOT NULL,
        subject text COLLATE \"C\" NOT NULL,
        expires_at bigint NOT NULL,
        PRIMARY KEY (client, issuer, subject)
    );
    CREATE TABLE oidc_tokens (
        digest text COLLATE \"C\" PRIMARY KEY,
        expires_at bigint NOT NULL
    );
    CREATE INDEX oidc_token_expiry ON oidc_tokens (expires_at);",
    // Changed by what ends every session of an account. See `kept`.
    "ALTER TABLE users ADD COLUMN session_mark text COLLATE \"C\" NOT NULL DEFAULT ''",
    "CREATE TABLE outside_links (
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        issuer text COLLATE \"C\" NOT NULL,
        subject text COLLATE \"C\" NOT NULL,
        created_at bigint NOT NULL,
        PRIMARY KEY (issuer, subject),
        UNIQUE (user_id, issuer)
    );
    ALTER TABLE oidc_logins ADD COLUMN connect_user bigint;
    ALTER TABLE oidc_logins ADD COLUMN connect_session text COLLATE \"C\";",
    // The feed of changes, as `accounts::feed` makes it in a file.
    "ALTER TABLE users ADD COLUMN changed bigint NOT NULL DEFAULT 0;
    CREATE INDEX users_changed ON users (changed);
    UPDATE users SET changed=id;
    INSERT INTO settings(name,value) SELECT 'changes', coalesce(max(id),0)::text FROM users;
    CREATE FUNCTION next_change() RETURNS bigint LANGUAGE sql SET search_path FROM CURRENT AS
        $$ UPDATE settings SET value=(value::bigint+1)::text WHERE name='changes'
           RETURNING value::bigint $$;
    CREATE FUNCTION account_changed() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS
        $$ BEGIN NEW.changed := next_change(); RETURN NEW; END $$;
    CREATE TRIGGER account_changed BEFORE INSERT OR UPDATE OF address,name,facts,verified_at
        ON users FOR EACH ROW EXECUTE FUNCTION account_changed();
    CREATE FUNCTION passkey_changed() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS
        $$ BEGIN
            IF TG_OP='DELETE' THEN
                UPDATE users SET changed=next_change() WHERE id=OLD.user_id;
            ELSE
                UPDATE users SET changed=next_change() WHERE id=NEW.user_id;
            END IF;
            RETURN NULL;
        END $$;
    CREATE TRIGGER passkey_changed AFTER INSERT OR DELETE OR UPDATE OF name
        ON passkeys FOR EACH ROW EXECUTE FUNCTION passkey_changed();",
    // The provider's grants, codes and tokens. See `idp`.
    "CREATE TABLE oidc_grants (
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        client text COLLATE \"C\" NOT NULL, scopes text COLLATE \"C\" NOT NULL,
        granted_at bigint NOT NULL, expires_at bigint NOT NULL,
        asked bigint NOT NULL DEFAULT 0, PRIMARY KEY (user_id, client)
    );
    CREATE TABLE oidc_issued (
        digest text COLLATE \"C\" PRIMARY KEY, kind text COLLATE \"C\" NOT NULL,
        family text COLLATE \"C\" NOT NULL,
        user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        client text COLLATE \"C\" NOT NULL, scopes text COLLATE \"C\" NOT NULL,
        sid bigint NOT NULL, mark text COLLATE \"C\" NOT NULL,
        redirect text COLLATE \"C\" NOT NULL, state text COLLATE \"C\" NOT NULL,
        nonce text COLLATE \"C\" NOT NULL, challenge text COLLATE \"C\" NOT NULL,
        auth_at bigint NOT NULL, expires_at bigint NOT NULL
    );
    CREATE INDEX oidc_issued_family ON oidc_issued (family);
    CREATE INDEX oidc_issued_user ON oidc_issued (user_id, client);
    CREATE INDEX oidc_issued_expiry ON oidc_issued (expires_at);
    CREATE INDEX oidc_issued_session ON oidc_issued (sid);
    CREATE TABLE oidc_notices (
        client text COLLATE \"C\" NOT NULL, subject text COLLATE \"C\" NOT NULL,
        tries bigint NOT NULL DEFAULT 0, due_at bigint NOT NULL,
        PRIMARY KEY (client, subject)
    );
    CREATE FUNCTION oidc_signed_out() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS
        $$ BEGIN
            IF OLD.sid IS NOT NULL AND OLD.user_id IS NOT NULL THEN
                IF TG_OP='DELETE' THEN
                    IF OLD.expires_at > extract(epoch FROM clock_timestamp()) THEN
                        DELETE FROM oidc_issued WHERE sid=OLD.sid;
                    END IF;
                ELSIF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
                    DELETE FROM oidc_issued WHERE sid=OLD.sid;
                END IF;
            END IF;
            RETURN NULL;
        END $$;
    CREATE TRIGGER oidc_signed_out AFTER DELETE OR UPDATE OF user_id ON browsers
        FOR EACH ROW EXECUTE FUNCTION oidc_signed_out();",
];
