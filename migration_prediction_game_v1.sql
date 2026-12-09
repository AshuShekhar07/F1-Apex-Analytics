-- Prediction game v1: players pick each race's podium, pole and Safety Car before qualifying
-- and compare with friends in small leagues (app/routers/game.py, prediction_game_v1.py).
-- Players are Supabase Auth users (user_id = the token's sub). Nothing here is read by the
-- prediction models. Every statement is idempotent: the API and the pipeline both run this file.

-- each weekend's session start times (UTC), from the calendar, including sessions not run yet:
-- picks lock when the Grand Prix qualifying starts
CREATE TABLE IF NOT EXISTS race_schedule (
    race_id      INTEGER NOT NULL REFERENCES races(id),
    session_type VARCHAR(5) NOT NULL,
    start_utc    TIMESTAMP NOT NULL,
    source       VARCHAR(20) NOT NULL DEFAULT 'fastf1',
    PRIMARY KEY (race_id, session_type)
);

CREATE TABLE IF NOT EXISTS players (
    user_id      UUID PRIMARY KEY,
    display_name VARCHAR(40) NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT now(),
    last_seen    TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS race_picks (
    user_id    UUID NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    race_id    INTEGER NOT NULL REFERENCES races(id),
    p1         INTEGER NOT NULL REFERENCES drivers(id),
    p2         INTEGER NOT NULL REFERENCES drivers(id),
    p3         INTEGER NOT NULL REFERENCES drivers(id),
    pole       INTEGER REFERENCES drivers(id),
    safety_car BOOLEAN,
    joker      BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMP NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, race_id),
    CHECK (p1 <> p2 AND p1 <> p3 AND p2 <> p3)
);

CREATE INDEX IF NOT EXISTS idx_race_picks_race ON race_picks (race_id);

CREATE TABLE IF NOT EXISTS leagues (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(40) NOT NULL,
    owner_id    UUID NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    invite_code VARCHAR(12) NOT NULL UNIQUE,
    season_year INTEGER NOT NULL,
    created_at  TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS league_members (
    league_id INTEGER NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
    user_id   UUID NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
    joined_at TIMESTAMP NOT NULL DEFAULT now(),
    PRIMARY KEY (league_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_league_members_user ON league_members (user_id);

-- On Supabase, its Data API reaches tables in this schema with the public anon key that the
-- website now carries for sign-in. Nothing uses that API (the website talks to our API only),
-- so its roles get no access to these tables, now or later. A no-op on other PostgreSQL servers.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated';
        EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated';
    END IF;
END
$$;
