# KScript libraries

Optional source packages for [KScript](https://github.com/orimovo/kscript-lang). Each package declares its exports in a local manifest. The compiler, VM and host permissions live in the language repository.

| Package | Responsibility |
| --- | --- |
| [kscript/bucket](libraries/kscript-bucket/README.md) | Files on S3 or a server like it: read, write, list, copy, move, signed links |
| [kscript/run](libraries/kscript-run/README.md) | Named environments, startup steps, reloads and managed services |
| [kscript/console](libraries/kscript-console/README.md) | Tables, Markdown, DONE or FAIL steps and timing in a terminal |
| [kscript/report](libraries/kscript-report/README.md) | Caught failures and log lines to Sentry, a web address, mail or a file |
| [kscript/convert](libraries/kscript-convert/README.md) | Read and write JSON, YAML and CSV as lists and maps, with the line of an error |
| [kscript/mcp](libraries/kscript-mcp/src/index.kscript) | The assistant server of `kscript mcp`: search and read the docs, look names up, check, format and run code |
| [kscript/lsp](libraries/kscript-lsp/src/index.kscript) | Language server capabilities, signatures, navigation, refactors, tokens and editor replies |
| [kscript/chrome](libraries/kscript-chrome/README.md) | Chrome syntax highlighting for GitHub and web examples |
| [kscript/ide](libraries/kscript-ide/README.md) | VS Code extension with generated snippets, Add Import, Make, offline docs, tests and debugger |

The editor indexes open files by default. With preview extension 0.4.2 and a matching developer CLI, use **KScript: Select Project for Navigation** in a trusted workspace to include closed files in one folder for this session.

The KScript installer downloads the [latest stable library release](https://github.com/orimovo/kscript-libraries/releases/latest) for developer installations. It checks the catalogue and VSIX, then tests compatibility before replacing an installation. Run the installer again to update. Use `--libraries-tag catalog/NUMBER.ATTEMPT` to pin a published release. Air-gapped installations can use the native installer's prepackaged catalogue. The production profile omits both files.

The CLI supplies bounded transport and compiler data. Opening a project cannot select replacement protocol handlers. The libraries are [tested with KScript main](#tested-with-kscript-main). A catalogue containing a prerelease package stays off the stable channel.

For the 0.2.0 editor maintenance release, the manual `stable_editor` workflow option rebuilds the stable 11.1 catalogue with just the new IDE and LSP packages. It checks the resulting channel and preserves the stable HTTP adapter and web lock. The normal push workflow continues to test and publish the complete preview catalogue. The maintenance job refuses to supersede a newer stable release.

## Application packages in preview

Try the [reading list](examples/fullstack/README.md) for a complete request from sign-in through a guarded route, a typed model and a queued background job. It serves English and French pages, exposes private JSON and shows how to replace a component package. The public preview runs on loopback HTTP with `kscript serve`. Browser accounts use a fixed HTTPS origin and secure cookies.

Close an issue with a plain form or a component in the [issue tracker](examples/issues-web/README.md): a team-scoped store, typed views and an outbox. Drag tasks between columns on the [task board](examples/board/README.md), with a database behind it. You write no browser script.

Run the application and the executable library examples with a matching developer CLI and the optional service provider. The checks create disposable accounts and data.

```sh
python3 -B tests/fullstack.py /path/to/kscript /path/to/kscript-services
python3 -B tests/readme_examples.py /path/to/kscript /path/to/kscript-services
```

Each fenced KScript example gets a locked compiler check. For examples that need an external service, a display or an executable, the runner verifies that the operation is denied without the corresponding grant. It parses JSON and checks shell syntax without running shell commands.

The [notebook walkthrough](examples/notebook/README.md) builds an API with a private note per account. The preview needs a matching KScript compiler that supports `export const`, `parts`, shared dependencies and explicit service grants. Existing stable releases have a different catalogue. Choose an [optional prebuilt provider](services/README.md) for applications that need native services. Review the [signature and rollback checks](registry/README.md) before distributing packages.

| Application need | Packages |
| --- | --- |
| One import for a normal page: views, components, routes, requests and responses | [website](libraries/kscript-website/README.md), from KScript 0.17.0 |
| The development tools in one `lib add` | [dev](libraries/kscript-dev/README.md) (a bundle), after KScript 0.18.0-rc.1 |
| The packages of an application with pages | [web-app](libraries/kscript-web-app/README.md) (a bundle), after KScript 0.18.0-rc.1 |
| The packages of an HTTP API | [api-app](libraries/kscript-api-app/README.md) (a bundle), after KScript 0.18.0-rc.1 |
| The packages of a desktop application | [desktop-app](libraries/kscript-desktop-app/README.md) (a bundle), after KScript 0.18.0-rc.1 |
| Database transactions, migrations and typed models | [sql](libraries/kscript-sql/README.md), [migration](libraries/kscript-migration/README.md), [orm](libraries/kscript-orm/README.md), [database](libraries/kscript-database/README.md) for the tables of your models |
| Browser sessions with values, tokens for programs, mailed sign-in links, account recovery and administration, random tokens and password hashing | [auth](libraries/kscript-auth/README.md), [crypto](libraries/kscript-crypto/README.md), [account forms and separate mail sender](examples/browser-auth/README.md), [sign-in links and account settings](examples/accounts/README.md), [passkeys](examples/passkeys/README.md), [a guest's basket and tokens for programs](examples/basket/README.md) |
| Values for a visitor before any sign-in | [session](libraries/kscript-session/README.md) |
| API contracts, route listings and JSON strings | [openapi](libraries/kscript-openapi/README.md), [json](libraries/kscript-json/README.md) |
| Invoices, reports and letters as PDF, Word, HTML, Markdown or plain text | [document](libraries/kscript-document/README.md), [pdf](libraries/kscript-pdf/README.md), [word](libraries/kscript-word/README.md), [invoice](libraries/kscript-invoice/README.md), from KScript 0.17.0. See [an invoice to download and to save](examples/invoice/README.md) |
| Markdown and scoped styles | [markdown](libraries/kscript-markdown/README.md), [style](libraries/kscript-style/README.md) |
| Test helpers, and tests that open pages of your site | [test](libraries/kscript-test/README.md), [test-app](libraries/kscript-test-app/README.md) from KScript 0.17.0 |
| Offline guide and library reference for `kscript docs` | [docs](libraries/kscript-docs/README.md) |
| Ranked search, cache entries and disk storage | [search](libraries/kscript-search/README.md), [search server](libraries/kscript-search-server/README.md), [cache](libraries/kscript-cache/README.md), [storage](libraries/kscript-storage/README.md) |
| Mail through SMTP or SendGrid, from a queue, with files, caught in tests, and failures by mail | [mail](libraries/kscript-mail/README.md) |
| Language models: answers, checked values and tools | [ai](libraries/kscript-ai/README.md) |
| Managed workers, interval schedules, retries, and failed jobs with their reasons | [queue](libraries/kscript-queue/README.md) |
| Jobs and functions at calendar times in a time zone | [schedule](libraries/kscript-schedule/README.md) |
| Log lines with fields, as text or JSON, for the KScript after 0.18.0 | [log](libraries/kscript-log/README.md) |
| Typed jobs, queue blocks, workers and batches, `job Name(queues: [Q]) { fields }` | [job](libraries/kscript-job/README.md), [worker](libraries/kscript-worker/README.md) |
| Something that happened, and the jobs that react to it, `event OrderPlaced { id: int }` | [event](libraries/kscript-event/README.md) |
| Typed HTML views, `view Name(book: Book) { … }`, and the document around a page | [view](libraries/kscript-view/README.md) |
| Live parts of a page: a component keeps its own values, runs actions, searches while you type and takes files, with no JavaScript to write | [component](libraries/kscript-component/README.md) |
| Routing, forms, validation and server-rendered actions | [text routes](libraries/kscript-routes/README.md), [http](libraries/kscript-http/README.md), [web](libraries/kscript-web/README.md), [middleware and guards](libraries/kscript-middleware/README.md) |
| Outbound HTTP and HTTPS | [client](libraries/kscript-client/README.md) |
| Try work again, with a growing wait and a condition | [retry](libraries/kscript-retry/README.md) |
| Deployment health checks and rollback | [release](libraries/kscript-release/README.md) |
| Windows with menus, and apps to open with a double click | [desktop](libraries/kscript-desktop/README.md), [samples](examples/desktop/README.md) |

A package can keep its public contract in [src/types.kscript](libraries/kscript-web/src/types.kscript) and implementations in [src/index.kscript](libraries/kscript-web/src/index.kscript). The manifest lists declaration files under `parts`. Consumers import one namespace. The installer, pins and locks cover both files.

## Run a server-rendered page

Try the [multilingual HTTP app](examples/localized/README.md) for typed routes, translations, escaped HTML and tested error responses.

Follow the [HTTP example and limits](libraries/kscript-http/README.md) with the developer CLI. The [application](libraries/web.kscript) imports [file I/O](libraries/kscript-io/README.md) and [HTTP](libraries/kscript-http/README.md). Its [components](libraries/_components/home.kscript) call the [HTML renderer](libraries/kscript-html/README.md) in KScript. The page needs no JavaScript, YAML or separate template engine.

````kscript
import "kscript/html" as html

export fn render(name: string): string {
    let card = ```html
<article class="hello-card">
  <h1>Hello, {name}!</h1>
</article>
```
    return html.render(card, {name: name})
}
````

The template is trusted markup. The renderer accepts slots in text positions and escapes values once. A name containing `{name}` stays literal. An application imports components explicitly, which lets the compiler check their signatures and the resolver lock their dependencies.

## Dates and data exchange

The [calendar app](examples/calendar/main.kscript) converts a timestamp with an offset to UTC and adds calendar days. The [codecs app](examples/codecs/main.kscript) reads CSV and builds a URL query with repeated keys. All three packages run in the VM and standalone executables without host grants.

Use a developer CLI built from [5882b7c](https://github.com/orimovo/kscript-lang/commit/5882b7ccc25738f603a701413646535f6e9bffd0) or later with a catalogue containing these packages. Version 0.1.3 lacks the UTF-8 and floor division methods they use. From 0.1.0-rc.4, `kscript/calendar` is tested with KScript 0.16.0.

```sh
kscript lib add kscript/calendar@rc
kscript lib add kscript/csv
kscript lib add kscript/query@rc
```

## XML data

[kscript/xml](libraries/kscript-xml/README.md) reads and writes small XML documents as plain data. It has no filesystem or network permissions. The caller chooses how to obtain and store the text.

```kscript
import "kscript/xml" as xml

let book = xml.read('<book id="7">Tea &amp; coffee</book>')
echo book.attributes.id
echo xml.write(book)
```

## Settings

[kscript/settings](libraries/kscript-settings/README.md) gives an application its settings as one typed value, from the environment, a `.env` file, `kscript.json` or a default. It needs a KScript release after 0.16.0.

## Terminal and files

[kscript/terminal](libraries/kscript-terminal/README.md) asks for text, numbers, passwords and choices, and prints coloured text. A script you run yourself needs no flag for it.

[kscript/io](libraries/kscript-io/README.md) reads, creates, changes, lists, copies, moves and deletes files. Each folder needs `--read`, `--write` or `--edit`.

## Verify a change

Push the branch and read its run:

| Run | Starts | Covers |
| --- | --- | --- |
| [Branch tests](.github/workflows/branch.yml) | Every push to a branch without an open PR, or `gh workflow run branch.yml --ref BRANCH` | Every check on Linux. A push uses the kscript-lang branch of the same name, or main when there is none. A run by hand uses main, or the branch in `-f compiler=BRANCH` |
| [PR checks](.github/workflows/quick.yml) | Every PR update | Release and API checks, package tests and examples on Linux with the deciding compiler |
| [KScript libraries](.github/workflows/libraries.yml) | Queue pushes, changes to the queue policy, merge groups, main, or `gh workflow run libraries.yml --ref BRANCH` | Linux, Windows, macOS and ARM64, with the [deciding KScript](#tested-with-kscript-main). Only its `ci-ok` lets a PR merge |
| [Other KScript](.github/workflows/other-kscript.yml) | By hand, `gh workflow run other-kscript.yml --ref BRANCH`, and changes to the queue policy. A queue push stops at its first job when the PR checks cover the commit | The jobs of Branch tests with the other KScript. Runs every test, also after one failed. Stops nothing |

`gh run list --branch BRANCH` finds a run and `gh run view RUN_ID --log-failed` shows what failed. An older branch needs these files first, so merge main into it. Both runs use the lists in [tools/test_packages.sh](tools/test_packages.sh) and [tools/test_services.sh](tools/test_services.sh). Add a new check there. On branches the service list runs in twelve jobs. [The planner](tools/service_parts.kscript) assigns the longest checks first using [recorded seconds](tools/service_times.txt). It reserves 70 seconds on each of workers 1 and 2 for their halves of the MySQL and MariaDB checks. New checks run on worker 1 until a timing is recorded. Each run names every test with its time and ends with the ten slowest. Update the timings from the service jobs to rebalance the workers. Branch tests, PR checks and Other KScript build the host, catalogue and native service once for all twelve jobs. The host and the native service come from [a cache](.github/actions/service-binaries/action.yml) when neither the compiler commit nor, for the service, `services/` has changed. [Main fills it](.github/workflows/service-cache.yml), and publishing never reads it. Each job still starts its own stores.

[Scurry Preflight](.github/workflows/prebuild.yml) builds same-repository PRs targeting main, including drafts. A newer push cancels older builds. Temporary PRs under `mergify/merge-queue/` skip Preflight because the queue looks up the original PR head. The queue push still runs full CI on the candidate.

The queue and ordinary non-main dispatches can reuse executables from a successful Preflight run. Scurry checks the current PR, source tree, hosted image, OS, architecture and artifact digest. Each host key also binds the build profile, compiler build inputs, Rust and Cargo versions. Native keys include the platform toolchain. Missing, incomplete or invalid bundles fall back to the locked builds in that run. On main pushes only test compilers, isolated companion test harnesses and the Intel desktop test harnesses can be restored, after Scurry checks the merged tree excluding only the top-level `progress/` notes, PR head, successful Preflight and producer receipt. Publishable binaries never come from Preflight. Release requests and custom compiler runs build independently.

For a [reviewed compiler build](tools/pr_host.py), edits to the contents of the compiler’s root `PROGRESS.md`, `SCRATCHPAD.md` and `SUGGESTIONS.md` can reuse a test host. The key keeps the paths and file modes. It still covers the embedded README and guide chapters. If the build scripts or embeds change, or the scan fails, the key includes the notes again.

The [package workflow](.github/workflows/prebuild-package.yml) groups Preflight jobs by target platform. Expand a group such as `package-windows-x64` to see its host and native builds. One discovery job selects the compiler and shares the pinned Git objects with all six groups. Workers check the revision before use and fetch the same commit if discovery supplied only the pin. Each group runs its builds in parallel. `package-intel` targets Intel macOS on Apple Silicon.

| Preflight build | Checks that still run in CI |
| --- | --- |
| Linux, macOS and Windows package hosts | Package commands against the new catalogue, including the Linux browser and service suites |
| Desktop debug host and window program on all six platforms | Clippy, Cargo tests, window and app checks, and Linux ABI checks |
| Service and registry executables and native test harnesses | Each native test runs with its original filters. Linux x64 runs every live service check against fresh stores, using the release-profile test executables or a local build. |
| Linux release-profile cost host | Compare deployed web applications against the baseline with the instruction profiler |

In the full run, expand `service-shards` for the Linux workers, `mac-package-host` for macOS package worker 0 and `mac-package-shards` for workers 1 and 2, `libraries` for Windows packages and `linux-packages` for Linux packages and browsers. The custom library builds, native companions, desktop checks and compiler tests each have their own group too. The parent workflow owns `ci-ok`, tagging, signing and publication.

[Full CI](.github/workflows/libraries.yml) resolves one compiler revision in `discover`. The `versions` job publishes the service plan first, then runs the API, catalogue, packaging and compiler checks in parallel. The service plan can start immediately. Native producers wait for discovery to identify any reusable signed binaries. After discovery, browser jobs install all three browsers. The fourteen service workers install Redis while the Linux host and companion start. Each waits for the host, companion and catalogue from this run before executing its assigned tests. Within each service worker, selected independent fixtures can run with their own PostgreSQL cluster alongside the remaining commands. Redis launchers and tests that reserve a port before starting their application stay together. Both groups must report every assigned command exactly once. Stable editor runs still use one group. Two macOS package workers prepare alongside their host after discovery. They wait for the catalogue and this attempt’s Scurry bundle. Both can spend extra runner time waiting on a cold build. Intel application checks prepare their toolchain while the compiler and window build independently.

Scurry schedules the worker command tests separately for SQLite, PostgreSQL and Redis. Each assignment requires its own store and runs the real job, process and queue checks. SQLite also runs the application and deadline checks. The ordinary command without `--only` still covers the available stores in sequence.

The two `typed-servers` workers each start disposable MySQL and MariaDB servers. They split the same 29 scripts on each database, resetting it before each script. The branch workflow runs the full list on both servers in one job.

Scurry waits up to 20 minutes for the exact inputs in this workflow run. The desktop application matrix allows 30 minutes for its platform's native build. The test workers use the original platform-specific desktop dependency cache keys. Workers download the same immutable artifacts as before. Missing inputs fail the job. On retries Scurry checks each named producer's latest result before allowing the download. Workers still verify the exact compiler commit. Preflight keys for compiler binaries omit the external compiler repository’s CI files, tools, tests, site and progress notes. They retain embedded guides, examples, Cargo inputs and unknown paths. Symlinks or submodules force exact commit identity. Libraries workflows and build tools remain inputs. Run all jobs together to regenerate Scurry plans and results for a new attempt. The merge and publication gates still require both the producers and the workers to pass.

The macOS package host publishes one Scurry plan and bundle, then runs worker 0 on the same Mac. It sets the producer files aside and restores the runner’s original Rust toolchain for the tests. All three native workers download the published bundle, unpack it in a fresh directory and use the candidate catalogue. Linux verifies their receipts and saves timing samples for the Apple Silicon planner. The shared history uses the macOS-ARM64 platform key. Executables stay in their original platform caches. The verifier requires one successful receipt per active command from the package script. The [initial durations](.scurry/packages.json) came from job 161239982337. New checks enter through the script, independently of timing history.

On pushes to main, [discovery](tools/signed_source.py) checks the last successful main push. It requires a published tag on that exact ancestor, successful hosted release jobs and a signed index verified with the separately pinned Linux verifier and public key. The index covers services and registry binaries directly. It authenticates the catalogue containing the desktop hashes. Discovery has read access only.

Each [native producer](tools/signed_native.py) checks the platform, runner image, SDK, toolchain, flags, scripts, workflows and source files against the prior hosted job's receipt. A matching producer downloads only its own executable or pair and checks every byte against the signed digests before staging. The first run, absent logs, changed inputs or any verification miss trigger clean builds. Release requests and manual runs keep building independently. No test result is reused. Current-run ABI checks, native startup, tests, archive checks and publication gates still apply. The publisher verifies this run's digests and signs a new index.

Apple Silicon runners cross-compile the Intel desktop test host, window program, services and registry with the `x86_64-apple-darwin` Rust target. Any rebuild uses a clean target and the locked release profile. Main and release jobs never restore a Cargo build cache or a PR bundle for a shipped binary. Each executable must have a single x86_64 slice and the macOS 10.12 deployment target before its digest is recorded. The Intel companion test worker starts the services and registry executables from this run with disposable settings. Intel application tests use the same window executable as the publisher.

Preflight also compiles Intel test harnesses on Apple Silicon. On a main push, the Apple Silicon companion test worker relays the verified Intel companion harnesses. The separate desktop test host forwards the verified desktop harnesses before preparing the compiler. These workers forward a miss marker when a bundle is unavailable. The main release builders never handle either PR bundle. On an eligible branch or queue run, the ARM window and companion builders forward verified test bundles to their Intel workers before starting the program builds. Each Intel worker accepts only its named bundle from the current run attempt, checks the exact executable list and x86_64 architecture, and uses a native Cargo build on a miss. All Intel test harnesses and GUI checks still run on Intel. The first main attempt allows up to 90 seconds for an active companion relay. Other attempts keep the 45-second limit.

For Intel desktop tests, Mergify queue pushes restore the same Rust dependency cache as main. Only main saves it. Both compile without developer debug symbols and still run Clippy, documentation tests and all three native test executables. The shipped programs use separate builds.

Catalogue assembly starts as soon as the native files are available. Tagging and publication still require the build, test and catalogue jobs to succeed.

The package and service jobs build an optimised test host with 16 codegen units and link-time optimisation disabled. Only the compiler's debug test harness skips optimisation of its temporary programs. The deployed cost check and published native tools keep their release settings. The failure log test builds a native program while independent web tests run on the same machine. Ecosystem runs keep the original order for their shared results file.

On Linux, Windows and Apple silicon, a separate application runner prepares the pinned compiler during the desktop release build. It uses a verified Preflight host or builds one locally, then Scurry waits for its own platform’s window binary from this run. The application runner runs Clippy before waiting for the window binary. Linux also runs the toolkit tests on the same Ubuntu image before installing display packages. Windows x64 and ARM64 prepare Mesa alongside Clippy. The Windows toolkit tests omit debug symbols but keep debug assertions. Windows and Apple silicon run toolkit tests alongside the application tests. Both must succeed. Only main pushes save the application runner’s debug dependencies. Shipping builds never use this cache. On Intel macOS, the release binary, debug compiler and desktop test harnesses have independent runners. The Intel release build uses a clean target or verified signed programs on main. The Intel test runner keeps its own dependency cache. On main pushes it omits debug symbols from local development builds to reduce cache transfer while retaining debug assertions. The desktop test job always runs Clippy, unit tests, integration tests and Cargo doctests. It reuses the exact library, binary and view harnesses or runs the full Cargo test command locally. A fourth runner checks application files alongside the window tests as soon as both application inputs arrive. With a prebuilt compiler on Linux, the file suite runs on a separate Xvfb display alongside the real window tests. Packaging waits for all checks. Only one test opens windows at a time. Windows Preflight exercises timestamp restoration on a disposable file before compiling. Cache preparation rejects linked sources and Windows reparse points. The compiler artifact stays out of the release catalogue.

Full Linux CI runs the package checks and browser checks on separate runners using the same host and catalogue. Both gate merging and tagging. The package suite runs the full HTTP and policy checks, so the browser job uses `tests/live.py --browser-only` to avoid repeating them. Full CI puts the VM and standalone browser passes on separate runners. Each runs Chromium, Firefox and WebKit concurrently. Windows package checks on main pushes, the queue and default non-main branch benchmarks use four workers balanced by measured command times in `.scurry/windows.json`. Each worker checks its successful commands against the live package list. Manual main, release and custom compiler runs keep the full single-runner list. Each browser gets its own server and upload directory for each of the VM and standalone runs. The native companion jobs cache services and registry in separate Cargo targets because the cache action removes dependencies outside each workspace before saving. On Intel macOS one runner builds both binaries while another runs both release-profile test suites. Only the build runner uploads binaries and both runners must succeed before packaging. Linux release binaries still come from a separate Debian build.

The [workflow](.github/workflows/libraries.yml) builds the language host from one commit, checks the candidate MCP and LSP packages with real client transcripts, and runs the package tests on both the VM and standalone programs. The compiler tests run alongside the release builds. Linux package, service and relay tests use the same Linux CLI. After discovery the Debian build pulls the pinned image while installing Rust. Full CI discovers service commands from the same list and [Scurry](.scurry/services.yml) schedules them across fourteen Linux workers. Each starts private stores. Linux x64 Preflight also prepares the two Ubuntu release test harnesses separately from the Debian binaries. The gate runs all store, TLS, and database cases on the exact service harness or falls back to Cargo. The generator checks use their eleven existing `--only` selections. The relay job checks the VM and standalone separately from the workers, using scaled socket deadlines in a disposable fixture. The merge gate also exercises the original deadline boundaries with a virtual clock. The virtual clock checks the original five-minute deadline and a reset by traffic. These checks and the scaled real-socket test gate publication. The [nightly workflow](.github/workflows/relay-nightly.yml) runs the unchanged five-minute wall-clock test at 03:23 UTC and on manual dispatch. The service gate waits for every result and the relay before merging or tagging. Re-run all jobs together to create a fresh plan and result set. Project generation runs on a separate runner after the database command checks. Language compatibility keeps the original three parts. Queue tests overlap the scheduler with the README examples and the worker command with client waits. Queued mail and room heartbeat tests also run together. Each pair uses separate fixtures, and the compatibility recorder keeps its serial order. The package script overlaps four independent groups on each platform. In full macOS CI each worker runs only its assigned commands. The ecosystem recorder still gets the entire list in order. The native tests require a Rust toolchain on the test machine. For the web tests use a KScript CLI with host support and allow a temporary loopback listener.

```sh
python3 -B tests/web.py /absolute/path/to/kscript
python3 -B tests/middleware.py /absolute/path/to/kscript
python3 -B tests/xml.py /absolute/path/to/kscript
```

## Run a named environment

Use a development CLI with the matching catalogue and `KSCRIPT_ENV` unset. In a fresh directory, create `main.kscript` containing `echo "Local application"` and `checks.kscript` containing `echo "Test application"`. Save this definition as `environments.kscript`.

```kscript
import "kscript/run" as environment

environment local(default) {
    fn build(setup: Setup) => setup->run(as: script, entry: "main.kscript")->provide([Mailpit])
}

environment test(extends: local) {
    fn build(setup: Setup) => setup->without([Mailpit])->run(entry: "checks.kscript")
}
```

```sh
kscript lib add kscript/run
kscript run --list
kscript run --plan
kscript run --env test --plan
kscript deploy --lock
kscript
kscript run --env test
```

The [run library](libraries/kscript-run/README.md) supplies the setup and provider defaults. The local plan includes Mailpit settings. The test plan removes them and switches entry points. Review the plans before locking. The final commands print `Local application` and `Test application`. These scripts require no running services. Refresh the shared command lock after reviewing changes to the definitions or their dependencies.

Use `kscript make app demo --api` for a site or `kscript make lib acme/pricing pricing` for a reusable library. A site can opt into `run(as: site, reload: true)` to pick up valid edits on the next request. The [service and step guide](libraries/kscript-run/README.md#local-services-and-steps) covers pinned images, required variables and executable grants.

## Plan development and deployment

The [provider library](libraries/kscript-providers/README.md) builds structured argument lists for local runs and digest-pinned Docker jobs. It has no shell or Docker access. [The example](examples/providers/plans.kscript) keeps the planner out of production. [Tests](tests/providers.py) run both KScript backends, including the worker build, without contacting a registry or deploying a container.

## LaTeX docblocks

Import [kscript/latex](libraries/kscript-latex/README.md) as `latex` to validate the supported subset of TeX syntax in matching fenced blocks, and to turn a formula into MathML. The [example](examples/latex/main.kscript) returns the original text including backslashes. It does not run TeX or make a document safe for external processing. Use the KScript compiler at `f9a24cb` or later.

## Editor, debugger and tests

Install [kscript/ide](libraries/kscript-ide/README.md) with `kscript lib add kscript/ide` followed by `kscript ide install`. The prebuilt extension connects to the language server and [debugger](libraries/kscript-debug/README.md). F5 can stop at breakpoints and inspect locals in the VM. The debugger does not grant scripts access to host services.

Add [kscript/test](libraries/kscript-test/README.md) to an application with `kscript lib add kscript/test`. Use `kscript test` for recursive discovery or `kscript test path/to/math.test.kscript` to run a single file. Each named case runs with fresh VM state.

## Tested with KScript main

A change here needs no new KScript release and no change to its `catalogue.json`. It is tested with the latest [kscript-lang](https://github.com/orimovo/kscript-lang) main.

| KScript | Red there | Run |
| --- | --- | --- |
| kscript-lang main | Stops the change: no `ci-ok`, no version tag, no catalogue | KScript libraries |
| The newest release | Stops nothing. It is a report | Other KScript |

The catalogue records the commit that it was tested with, as `testedCompiler`.

The publishing run also says which KScript the catalogue works with ([tools/works_with.py](tools/works_with.py)): `>=X` when the newest release X compiles every library and the built-in tools, else `>X`, with a warning that says whether a library failed or the check could not run. A check that fails or cannot run never fails the job. The release still waits for the job, so it stops, as for every job, when the checkout, the download or the cache step fails or the job takes more than 30 minutes.

[works-with-alarm.yml](.github/workflows/works-with-alarm.yml) opens an issue while the newest run of main gives `>X`, and closes it when one gives `>=X` again. It looks after each run of main, and every six hours for a release that Cut release started. ⚠️ This proves that the libraries compile with X, not that they behave, and it does not compile the programs under `examples/`. Nothing reads the value yet: it goes into the signed package list, where `kscript update` will read it before it fetches a package.

⚠️ A catalogue can hold libraries that need more than the newest release has. A released KScript keeps the catalogue that its own release names, so it changes nothing by itself. A newer catalogue or library, taken by hand, can fail with that release:

| The change needs a newer KScript for | With the newest release |
| --- | --- |
| The `http`, `io`, `net`, `process`, `redis` or `service` adapter | Setup refuses the whole catalogue: `KS_CATALOG_INCOMPATIBLE` |
| Another reviewed adapter | The application does not check or lock |
| New syntax or a new function | The application does not check or lock |

The next KScript release ends that.

[tools/compilers.py](tools/compilers.py) resolves both compilers, once for each run. It also refuses a `kscript` range that would drop a published package from the catalogue, which is built for the newest release.

## Versioned packages

A pull request is red when an exported function changes so that an old call still builds and does something else, compared with the last `catalog/` tag. Give the function a new name or the argument a new type: `python3 -B tools/api_check.py`. A run on `main` compares again before it tags.

After every test of a run on main has passed on that commit, CI tags new package versions together in one atomic push. The catalogue waits for the same tests. A new job in [libraries.yml](.github/workflows/libraries.yml) must be added to `ci-ok` and, directly or through another, to `tag`. For example, `http/v0.2.0` identifies the HTTP directory at its release commit. All files under each package directory are immutable for that version. Bump the package version when changing its directory. A version such as `0.3.0-beta.2` or `0.3.0-rc.1` remains a prerelease. A separate `kscript/vX.Y.Z` tag can identify the library snapshot tested with a compiler release.

`kscript lib add kscript/http@latest` selects the stable version in the local CLI catalogue. Use an explicit version or range for a narrower requirement. The CLI fails if its snapshot has no match. No moving Git tag or network lookup changes an existing application.

A package that needs a newer compiler declares a range, for example `"kscript": ">=0.5.0"` in its `kscript.json`. `tools/catalog.py --compiler VERSION` leaves out a package whose range that compiler does not meet, so a catalogue release only ships packages its compiler can load. The CLI checks the same range and reports `KS_PACKAGE_VERSION` with the required range. Keep [compiler_range.py](tools/compiler_range.py) in step with the compiler's `Version::satisfies`. [The shared cases](tests/compiler_range_cases.txt) come from the compiler.

`libraries/rights.json` lists the rights of the first-party packages. ⚠️ A package that passes a function it was given straight on to one that has `handlers` there needs `handlers` too. Write the function at the call instead: `console.step(name, fn() => run())`.

### Cut release

A push to main releases by itself. Run **Cut release** from the Actions tab on `main` to publish a new catalogue without a new commit, for example after a compiler release or a failed publish.

1. Run it with `dry-run` on, the default. The summary lists the commit, compiler version, channel, commits since the last catalogue, new package tags and packages left out by their compiler range. It publishes nothing and does not run the package tests.
2. Run it again with `dry-run` off. It starts **KScript libraries** for that commit, which tests, tags, signs and publishes as a push does. It stops if main has moved or a release run on main is still in progress.

It does not change package versions. Bump them in a pull request. The KScript release is looked up again when the release runs.

## Typed application libraries

| Install with `kscript lib add` | Public API | Runtime access |
| --- | --- | --- |
| [kscript/policy](libraries/kscript-policy/README.md) | Named, deferred request checks | No host permissions |
| [kscript/routes](libraries/kscript-routes/README.md) | Lazy text handlers and typed guards | Explicit listener delegation and a runtime listener |
| [kscript/router](libraries/kscript-router/README.md) | Typed routes, groups, path parameters and method selection | None |
| [kscript/calendar](libraries/kscript-calendar/README.md) | Read, write, move and compare dates, with patterns, UTC offsets and cron schedules | None |
| [kscript/clock](libraries/kscript-clock/README.md) | The time now, today, and whether a date is past or to come | None |
| [kscript/random](libraries/kscript-random/README.md) | Secure random numbers, picks, shuffles, tokens and new ids, also time-ordered | None |
| [kscript/money](libraries/kscript-money/README.md) | Read, share and convert money, currencies, account and card numbers | None |
| [kscript/url](libraries/kscript-url/README.md) | Check and tidy web addresses, domain names and paths | None |
| [kscript/country](libraries/kscript-country/README.md) | Countries, languages and telephone numbers | None |
| [kscript/color](libraries/kscript-color/README.md) | Read, mix and write colours, and test their contrast | None |
| [kscript/unicode](libraries/kscript-unicode/README.md) | Unicode forms NFD, NFKD and NFKC | None |
| [kscript/units](libraries/kscript-units/README.md) | Convert between units of length, mass, volume and more | None |
| [kscript/timezone](libraries/kscript-timezone/README.md) | Offsets of every IANA time zone from 2000 to 2040, and cron lines that follow summer time | None |
| [kscript/csv](libraries/kscript-csv/README.md) | CSV reading and writing with quoted fields and a choice of separator | None |
| [kscript/document](libraries/kscript-document/README.md) | A document from parts, written as HTML, Markdown, LaTeX or text | None |
| [kscript/pdf](libraries/kscript-pdf/README.md) | A document as the bytes of a PDF file, without another program | None |
| [kscript/word](libraries/kscript-word/README.md) | A document as a Word file that a person can go on with | None |
| [kscript/invoice](libraries/kscript-invoice/README.md) | An invoice from its items: amounts, tax, total and balance | None |
| [kscript/zip](libraries/kscript-zip/README.md) | Files in one archive, as bytes | None |
| [kscript/query](libraries/kscript-query/README.md) | UTF-8 query pairs and optional form encoding | None |
| [kscript/i18n](libraries/kscript-i18n/README.md) | Language selection, local paths, translated messages, and numbers, money and times written for people | None |
| [kscript/http](libraries/kscript-http/README.md) | `Request`, `Method`, `StatusCode`, `receive`, `respond` | An explicit listener |
| [kscript/graph](libraries/kscript-graph/README.md) | Typed graphs from blocks, records or grids: routes, orders, loops, trees, and Mermaid and DOT text | None |
| [kscript/mask](libraries/kscript-mask/README.md) | `Mask`, `Run`, mask literals, grid matching and captures | None |
| [kscript/collections](libraries/kscript-collections/README.md) | Fold, find and sort lists, pad and trim text, percent-encode, code points and bit operations | None |
| [kscript/math](libraries/kscript-math/README.md) | Angles, logarithms, roots, rounding to decimal places, divisors, factorials and whole numbers of up to 1,000 digits, with the same digits on every system | None |
| [kscript/process](libraries/kscript-process/README.md) | `run` returns a `Result` with exit code and UTF-8 streams | One trusted executable with `--exec` |
| [kscript/net](libraries/kscript-net/README.md) | `line` and `exchange` for bounded text over TCP | One private or loopback IP and port with `--connect` |
| [kscript/redis](libraries/kscript-redis/README.md) | Values, counters and lists in Redis or Valkey, with a password and TLS | `kscript-services` with a [`redis` address](libraries/kscript-redis/README.md#address) |
| [kscript/providers](libraries/kscript-providers/README.md) | `Provider`, `Environment`, `Development` and `Deployment` plans | None |

Save examples that call `assert()` as `.test.kscript` files, including the [Chrome escaping check](libraries/kscript-chrome/README.md#publish-a-sample-from-kscript). In application code, use a refined type to constrain an argument or throw a named error when a request cannot proceed.

After `kscript lib add kscript/graph`, save this as `route.test.kscript` and run `kscript test`.

````kscript
import "kscript/graph" as graph

fn testRoute() {
    let roads = ```graph
A -- B (2)
B -- C (3)
A -- C (9)
```
    let route = graph.path(roads, from: "A", to: "C")
    assert(route?.cost == 5)
}
````

The [library build](.github/actions/build-library/action.yml) generates the VS Code extension from reviewed sources, compares two independent outputs and uploads the verified archive. Keep generated VSIX files out of Git. The compiler release uses this same build action at its pinned library revision.

## Download a library build

With Python 3 and a developer catalogue containing the requested build, run these commands from the repository root.

```sh
tools/kscript-library chrome extension
tools/kscript-library chrome download
```

The first command prepares a new directory for [Chrome's Load unpacked](libraries/kscript-chrome/README.md). The second saves the ZIP. Use `--catalog PATH` for a trusted local copy of a specific release catalogue and `--archive PATH` for offline use. The digest check relies on the authenticity of the catalogue you select.

## Custom CI builds

Normal catalogue releases attach each additional build as `library-<slug>.zip` with the release tag, size, version and SHA-256 in the catalogue. A single ZIP passes through unchanged. Other files are zipped together. The IDE retains its dedicated VSIX and stable editor maintenance releases exclude new builds.

Most packages ship their KScript source and need no build. For a package with an additional artifact, add `ci/build.sh` inside its package directory. The [IDE build](libraries/kscript-ide/ci/build.sh) is a working example. CI discovers these files without executing them. Each selected package gets a fresh Ubuntu job with read-only repository permissions. No package build runs in the tag job or on an end user's machine.

The script runs with Bash from the package root. Write all deliverables under the fresh, absolute `KSCRIPT_OUTPUT_DIR`. The runner also sets `KSCRIPT_PACKAGE`, `KSCRIPT_VERSION`, `CI`, `PATH`, `HOME` and `TMPDIR`. It rejects failed builds, empty directories, hidden outputs and links before publishing the `library-<slug>` artifact. Review build scripts as executable code. A filtered environment does not sandbox a process. Use disposable builders without secrets.

```sh
python3 -B tools/builds.py --list
python3 -B tools/builds.py ide --output target/editor
python3 -B tests/builds.py
python3 -B tools/catalog.py --editor target/editor/kscript-ide.vsix --compiler 0.17.0 --output target/catalog
python3 -B tests/catalog.py
```

Use a new output path on each run. A compiler release opts into a named package build at an exact commit and verifies the expected files and digest. A new build script alone cannot add files to KScript distributions.

## Deploy an environment

Use a development CLI with block discovery and a matching catalogue. Save the [two-target example](examples/deploy/environments.kscript) as `environments.kscript` at the project root. Run these commands there to inspect both Compose plans offline.

```sh
kscript lib add kscript/providers
kscript lib add kscript/docker
kscript deploy --list
kscript deploy --env staging --plan
kscript deploy --env production --plan
kscript deploy --lock
```

Deployment providers such as [Fly](providers/kscript-fly/README.md) live under `providers/kscript-*`. Reusable libraries, including shared planning code, live under `libraries/kscript-*`. Both trees share the same package namespace and release catalogue. For example, install Fly with `kscript lib add kscript/fly` and import `kscript/fly`.

The [providers library](libraries/kscript-providers/README.md) builds immutable settings. Staging inherits the production site with a different port. The [Docker provider](providers/kscript-docker/README.md) registers `deploy` and turns each target into a Compose plan. To use another provider, install its package and copy its import and **bare** `environment { ... }` block into `environments/staging.kscript`. Leave out the assignment and the calls after the block. Use one unique literal name per target across the root file and directory.

| Task | Command providers |
| --- | --- |
| Run an application | [Docker Compose](providers/kscript-docker/README.md), [Compose over SSH](providers/kscript-server/README.md), [documentation site over SSH](providers/kscript-docs-site/README.md), [static files over SSH](providers/kscript-static-site/README.md), [systemd over SSH](providers/kscript-systemd/README.md), [Fly](providers/kscript-fly/README.md), [Kubernetes](providers/kscript-kubernetes/README.md) |
| Manage traffic, certificates and backups | [Caddy](providers/kscript-caddy/README.md), [Nginx](providers/kscript-nginx/README.md), [Let's Encrypt](providers/kscript-lets-encrypt/README.md), [database backups](providers/kscript-backups/README.md) |
| Provision data services | [PostgreSQL](providers/kscript-postgres/README.md), [MySQL](providers/kscript-mysql/README.md), [MariaDB](providers/kscript-mariadb/README.md), [Redis](providers/kscript-redis-provider/README.md), [Valkey](providers/kscript-valkey/README.md), [Meilisearch](providers/kscript-meilisearch/README.md), [RustFS](providers/kscript-rustfs/README.md), [Mailpit](providers/kscript-mailpit/README.md) |

For data services install [kscript/service-plan](libraries/kscript-service-plan/README.md) first with its default dependency labels. Use `kscript/redis-provider` for provisioning and [kscript/redis](libraries/kscript-redis/README.md) to talk to a running server.

Review the program, arguments, input and required variable names for each plan. Replace placeholders before deployment. Lock reviewed inputs with `kscript deploy --lock` and review `kscript.command-deploy.lock` after each change. Execution needs an absolute trusted executable path via `--exec` and explicit `--pass-env NAME` grants for the required variables. The child runs with the caller's operating system privileges. See the individual guides for prerequisites and recovery limits.

The [dispatch test](tests/provider_dispatch.py) checks all 17 providers together on Linux using disposable executables. Live deployments, image publishing and cross-provider recovery are outside that test.

A reviewer sets `ready-to-land` or comments `@mergifyio queue`. The [Mergify queue](.mergify.yml) takes one candidate at a time after GitHub Actions `ci-quick` passes. A push under `mergify/merge-queue/` starts every platform and service check. Only `ci-ok` on the candidate allows the queue to merge. PRs changing the policy run both stages because Mergify uses the policy on main. Tags and publication still wait for a successful full run on main.

On a single-parent push to main, Scurry can reuse a successful Preflight build only if the PR head, tested merge and pushed commit have identical trees. The parent must match the previous main and the PR base. Ambiguous PRs, changed inputs and missing evidence cause a local build. Every test still runs.

When Mergify closes an unmerged queue draft, Scurry checks the live draft and run again before cancelling the original CI push for its exact branch and commit. Reopened drafts, replacements, reruns and merged drafts are left alone. A state change between the final read and GitHub accepting cancellation remains possible.

### Temporary test artifacts

After successful CI, [cleanup](.github/workflows/artifact-cleanup.yml) removes only the named test transfers from that run. To repeat a successful suite, rerun all jobs together. Failed suites keep transfers until expiry for retries. Timing reports, diagnostics, release files and dependency caches are outside cleanup.

All Scurry actions use the moving `@latest` tag, including Preflight, workers, artifact waits, exchange and cleanup. New Scurry beta and stable releases can reach CI and release workflows without a Libraries PR. This trusts Scurry release maintainers with the permissions of each job, including `actions: write` for cleanup. If a Preflight upload or worker result upload fails, Scurry retries that upload once under the same immutable name. A second failure stops the job. Builds and tests do not repeat during the retry.

Preflight keeps the latest successful open PR head for up to two days. Merged builds remain available until the matching main run succeeds or retention expires. The [Scurry cleanup action](https://github.com/orimovo/scurry/blob/latest/cleanup/action.yml) reads GitHub metadata with the rules configured on main. Set `dry-run: true` to preview changes to the allowlist. It never downloads PR code or artifacts.
