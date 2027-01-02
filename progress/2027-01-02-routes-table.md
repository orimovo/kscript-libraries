# A route table that cannot serve is refused by any request

`post("")` inside `group("/people")` serves `POST /people`, as `post("/")` does. A path or a prefix that no request could match is refused at every route, also one written after the route that answered, so the first request of any kind finds it; before, only a request that reached that route did. `kscript/routes` 0.6.0-rc.30 (gap row C-63 of kscript-lang).

Not done: a route's table is run by each request, so nothing is refused before the first one. A `:name` that the router refuses is still found when a request reaches that route. Two routes with one method and path are not refused: the first answers, as before.

Checked: `libraries/kscript-routes/tests/plans.py` on Linux, VM and built.
