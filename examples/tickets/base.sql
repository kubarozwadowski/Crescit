SELECT count(*) AS matching
FROM tickets JOIN teams ON teams.id = tickets.team_id
WHERE teams.name = %(team)s AND tickets.priority >= %(priority)s;
