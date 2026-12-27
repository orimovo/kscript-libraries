# Early Preflight

Use Scurry v0.3.0-beta.4 for independent PR builds. On read-only branch or queue validation a successful producer can supply its own build before unrelated jobs finish. Scurry checks the attempt, runner and artifact receipt. Missing verification triggers a local build. Main and release paths remain independent. Reuse Ubuntu downloads for service test prerequisites after checking the package digest against the runner index.

Local workflow lint and targeted tests passed. Compare hosted full CI with the preceding profile benchmark, including speculative job time and test identities.
