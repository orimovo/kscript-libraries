# Develop in a container (15-027, partly)

`docker(develop: true, build: server.recipe(.., develop: true))` runs the project in Docker with its folder mounted read-only, beside the services of `provide(..)`. It is `kscript deploy NAME`, not `kscript run`.

Nothing reloads: `kscript serve` reloads only for a visitor of the same machine with a loopback listener, which a request into a container is not. Each run of the command starts the application again. Live reload needs host work.

Run by hand with Docker: the site answered, an edit showed after a second run, and the mount refused a write. CI checks the plans only.

The project needs a `.secrets` folder, which may be empty, and it is covered in every development container.
