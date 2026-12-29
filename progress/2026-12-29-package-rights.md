# The signed list of what first-party packages may do

`libraries/rights.json` declares the rights of the `kscript/` packages that need one. A release with a tag holds them as `kscript-rights-v1.json`, with the version of each package and the SHA-256 of its `kscript.json`, entry and parts, and the signed index lists that file. KScript does not read it yet.

| Right | Why a package has it |
| --- | --- |
| `service`, `listen` | `lib add` asks for it. `tests/rights.py` fails when the file and the compiler differ |
| `write`, `edit` | A download reaches the call. `tests/rights.py` compiles one with and without the right |
| `handlers` | The package calls a function of the program: `bucket` and `client` (the pieces of an upload), `console` (`step`), `database` (a seeder), `job` (`handle`), `queue` (`work`), `schedule` (`call`). `tests/rights.py` compiles one that reads a file, with and without the right |

`kscript/worker` needs no `handlers`: `job` calls the handler.

⚠️ The release job signs with a pinned earlier `kscript-registry`, which lists only the names that it knows. The new file is signed once a release holds the new signer and an administrator has moved `KSCRIPT_REGISTRY_SIGNER_TAG` and `KSCRIPT_REGISTRY_SIGNER_SHA256` to it.

Checks: `tests/catalog.py`, `tests/registry.py` (the new file is signed, and a changed or missing one is refused) and `tests/rights.py` with KScript main and #827. Not run: a release.

The release job uploads the list only when the signed index names it, and refuses to leave it out after a release that had it.
