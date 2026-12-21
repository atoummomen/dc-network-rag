-- Runs once, on first start of db1 (docker-entrypoint-initdb.d), in database "inventory".
CREATE TABLE items (id integer PRIMARY KEY, name text NOT NULL, qty integer NOT NULL);
INSERT INTO items (id, name, qty) VALUES (1, 'switch', 12), (2, 'cable', 300), (3, 'rack', 4);
