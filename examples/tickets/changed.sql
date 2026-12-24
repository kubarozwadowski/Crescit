SELECT count(*) AS matching
FROM tickets
WHERE team_id = (SELECT id FROM teams WHERE name = %(team)s)
  AND priority >= %(priority)s;
