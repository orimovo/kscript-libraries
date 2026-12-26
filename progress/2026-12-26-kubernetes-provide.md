# Kubernetes runs the services of `provide(..)` (row 15-045)

| Change | Detail |
| --- | --- |
| `kscript/kubernetes` 0.4.0 | Each service of `provide(..)` gets a NetworkPolicy that lets in the application alone, a Service and one replica: a StatefulSet and a claim with data, else a Deployment. They need a `namespace` other than `default` |
| Secrets | Read from `<app>-secrets`, which the person makes. `kubectl get secret` steps run before `apply` and fail for a Secret or a name that is not there |
| `kscript/run` 0.10.0 | A plan of several steps may hold `kubectl get secret` and `kubectl apply --filename -`, each with `KUBECONFIG` alone. No `digest`, and no template but `{{if .data.NAME}}{{end}}` |
| Needs `run(in: environment.docker)` | Otherwise the settings of the application point at `127.0.0.1` |

| Gap | |
| --- | --- |
| The error of a failed check | Gives the step number, not the name of the Secret. The host would have to show a text of the step |
| Fly and systemd | Still `external: true`, so the row stays Partly |
| MySQL and MariaDB | The container starts as in Docker. No driver was added |

Checks on macOS with a KScript built from main bd80185f: `providers/kscript-kubernetes/tests/plans.py`, `libraries/kscript-run/tests/plans.py` and `tests/destinations.py`. `kubectl` 1.36.1 was run against a stand-in API server on the loopback: the check exits with 0 for the names of a Secret and with 1 for one that is not there. On that failure `kubectl` writes the Secret, encoded, to its output, which the CLI captures and never shows. No cluster was used.
