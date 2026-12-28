## Scurry Preflight event encoding

Use v0.3.0-beta.7 on the Preflight upload paths so GitHub event files are
read as UTF-8 on Windows even with a legacy default encoding. Scurry PR 4
reproduced the failure under Windows-1252. Check the hosted Preflight
matrix and run actionlint on the workflows.
