# Help entries and bundles

27 December 2026. New bundles `kscript/dev`, `kscript/web-app`, `kscript/api-app` and `kscript/desktop-app` 0.1.0. `menu` entries in `kscript/mcp`, `kscript/schedule` and `kscript/queue`. Waits for KScript 0.18.0.

| Decision | Reason |
| --- | --- |
| `"kscript": ">0.18.0-rc.1"` | Earlier releases refuse `menu` and `bundle` as unknown keys |
| `kscript/job`, `worker` and `event` have the range too | They need `kscript/queue`, which a catalogue for an earlier release leaves out |
| App bundles hold what `kscript make app` and the examples import | `auth` comes with `make auth`, tests with `kscript/dev` |
