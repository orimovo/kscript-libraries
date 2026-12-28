#!/usr/bin/env bash
# Both the VM and standalone server run in the same loopback namespace as
# the browsers. No GitHub token, Docker socket or host home enters the image.
set -euo pipefail
image=mcr.microsoft.com/playwright:v1.62.1-noble@sha256:dcc5531e97840b9b5e794f2814476b21571c5124a3fca2267d73041f56e7580e
modules="$RUNNER_TEMP/browser/node_modules"

isolated() {
  # Use the Noble runner's Python in the matching Noble browser image.
  docker run --pull=never --rm --init --network "${network:-none}" --cap-drop ALL \
    --security-opt no-new-privileges --shm-size=1g --user "$(id -u):$(id -g)" \
    -v "$PWD:/work:ro" -w /work -v "$modules:/modules:ro" \
    -v /usr/bin/python3.12:/usr/bin/python3.12:ro -v /usr/lib/python3.12:/usr/lib/python3.12:ro \
    -e HOME=/tmp -e NODE_PATH=/modules -e BROWSERS \
    -e KSCRIPT_CATALOG=/work/target/catalog/kscript-libraries-v1.json \
    "$image" "$@"
}

# The browser needs a network interface to exercise online/offline changes.
# No other container joins this network. Do not expose a host gateway.
private_network() {
  network=$(docker network create --internal -o com.docker.network.bridge.gateway_mode_ipv4=isolated \
    "live-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$$") || return 1
  trap 'docker network rm "$network" >/dev/null' EXIT
}

case "$1" in
  prepare)
    npm install --prefix "$RUNNER_TEMP/browser" --ignore-scripts --no-audit --no-fund playwright@1.62.1
    if [[ -x /usr/bin/python3.12 && -d /usr/lib/python3.12 ]] &&
       timeout 90 docker pull --quiet "$image" &&
       private_network &&
       isolated python3.12 -B -c 'import sys; sys.path.insert(0,"tests"); import live' &&
       isolated node -e '
         const p = require("playwright");
         Promise.all(["chromium", "firefox", "webkit"].map(async name => {
           const browser = await p[name].launch();
           try {
             const page = await browser.newPage();
             if (!await page.evaluate(() => navigator.onLine)) throw Error(name + " offline");
           } finally { await browser.close(); }
         })).catch(error => { console.error(error); process.exitCode = 1; });'; then
      echo 'Using the pinned Playwright image'
      echo 'BROWSER_IMAGE_READY=yes' >> "$GITHUB_ENV"
    else
      echo 'Installing browser dependencies on the runner'
      "$modules/.bin/playwright" install --with-deps chromium firefox webkit
    fi
    ;;
  run)
    shift
    if [[ ${BROWSER_IMAGE_READY:-} == yes ]]; then
      private_network
      isolated python3.12 -B "$@"
    else
      NODE_PATH="$modules" python3 -B "$@"
    fi
    ;;
  *) exit 2 ;;
esac
