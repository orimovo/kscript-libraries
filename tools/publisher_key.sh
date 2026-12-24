#!/usr/bin/env bash
# Create the key that signs library releases and store it on GitHub.
# The private part goes from memory to the protected environment. It is never
# shown, never written to a file, and nobody can read it back.
# A lost or leaked key is replaced: run with --replace, then release KScript.
# No tracing, and no key in the environment of any command but the signing program.
set +ax -euo pipefail
unset seed

# With the host, so that GH_HOST cannot send the key to another one.
libraries=github.com/orimovo/kscript-libraries
compiler=github.com/orimovo/kscript-lang
environment=registry-release
secret=KSCRIPT_REGISTRY_SIGNING_KEY
# The approved signing program, from an earlier release. Change both together.
signer_tag=catalog/509.1
signer_sums=4939a1b154872c6577c97c409939acc8002480d1cd5a40bf40e6d11209895a51

fail() { echo "publisher_key.sh: $*" >&2; exit 1; }
digest() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

case "$*" in "") replace=false ;; --replace) replace=true ;; *) fail "usage: bash tools/publisher_key.sh [--replace]" ;; esac
case "$(uname -s)" in Darwin) system=macos ;; Linux) system=linux ;; *) fail "run this on macOS or Linux" ;; esac
case "$(uname -m)" in arm64 | aarch64) cpu=arm64 ;; x86_64) cpu=x64 ;; *) fail "unsupported processor" ;; esac
command -v gh >/dev/null || fail "install the GitHub command line first: https://cli.github.com"

for repository in "$libraries" "$compiler"; do
    admin=$(gh api "repos/${repository#*/}" --hostname github.com --jq .permissions.admin) && [[ "$admin" == true ]] ||
        fail "sign in with gh as an administrator of $repository. Nothing was changed."
done
existing=$(gh secret list -R "$libraries" --env "$environment" --json name --jq '.[].name') ||
    fail "GitHub refused to list the secrets of $environment. Nothing was changed."
if [[ "$existing" == *"$secret"* && $replace == false ]]; then
    fail "a key exists already. --replace makes a new one: installed KScript versions then refuse new catalogues until they are updated."
fi

work=$(mktemp -d)
changing=false
finish() {
    rm -rf "$work"
    if $changing; then echo "publisher_key.sh: not finished. No library release can be signed until you run the same command again." >&2; fi
}
trap finish EXIT
gh release download "$signer_tag" -R "$libraries" --dir "$work" \
    --pattern SHA256SUMS --pattern "kscript-registry-$system-$cpu"
[[ "$(digest "$work/SHA256SUMS")" == "$signer_sums" ]] || fail "SHA256SUMS of $signer_tag is not the approved one"
listed() { awk -v name="$1" '$2 == name { print $1 }' "$work/SHA256SUMS"; }
signer=$work/kscript-registry-$system-$cpu
[[ "$(digest "$signer")" == "$(listed "kscript-registry-$system-$cpu")" ]] || fail "the signing program does not match its digest"
chmod 700 "$signer"

seed=$(openssl rand -hex 32)
[[ "$seed" =~ ^[0-9a-f]{64}$ ]] || fail "could not make a random key"
public=$(KSCRIPT_REGISTRY_SIGNING_KEY=$seed "$signer" public-key)
[[ "$public" =~ ^[0-9a-f]{64}$ ]] || fail "could not derive the public key"

changing=true
gh variable set KSCRIPT_REGISTRY_PUBLIC_KEY -R "$libraries" --body "$public"
gh variable set KSCRIPT_REGISTRY_SIGNER_TAG -R "$libraries" --body "$signer_tag"
gh variable set KSCRIPT_REGISTRY_SIGNER_SHA256 -R "$libraries" --body "$(listed kscript-registry-linux-x64)"
gh variable set KSCRIPT_CATALOGUE_PUBLIC_KEY -R "$compiler" --body "$public"
# The key goes last: once it exists, everything that belongs to it does too.
# printf is part of the shell, so the key is in no command line.
printf %s "$seed" | gh secret set "$secret" -R "$libraries" --env "$environment"
changing=false
echo "Done. Public key: $public"
