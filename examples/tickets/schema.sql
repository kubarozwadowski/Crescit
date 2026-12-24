CREATE TABLE teams (id integer PRIMARY KEY, name text NOT NULL UNIQUE);
CREATE TABLE tickets (
    id integer PRIMARY KEY,
    team_id integer NOT NULL REFERENCES teams,
    priority integer NOT NULL
);
