# Group N2: own Redis scripts and grouped shared values

| Row | What | Test |
| --- | --- | --- |
| 10-024 | `redis.run(script, keys:, args:)`, off unless `redis` has `"scripts": true` in kscript-services.json. ⚠️ A script reaches every key | `tests/redis.py` (Redis 7) |
| 10-008 | `shared.put(key, v, ttl:, group:)` keeps the key readable; `shared.keys(group)` lists only those | `services/src/shared/tests.rs`, `tests/shared_state.py` |
