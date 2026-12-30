#!/usr/bin/env bash
# Create the key that signs library releases and store it on GitHub.
# The private part goes from memory to the protected environment. It is never
# shown, never written to a file, and nobody can read it back from GitHub.
# --1password VAULT also keeps a copy there, saved and checked before GitHub changes.
# A lost or leaked key is replaced: run with --replace, then release KScript.
# No tracing, and no key in the environment of any command but the signing program.
set +ax -euo pipefail
unset seed saved
# These would send the 1Password copy to another server, or change what op prints.
unset OP_CONNECT_HOST OP_CONNECT_TOKEN OP_FORMAT OP_DEBUG

# With the host, so that GH_HOST cannot send the key to another one.
libraries=github.com/orimovo/kscript-libraries
compiler=github.com/orimovo/kscript-lang
environment=registry-release
secret=KSCRIPT_REGISTRY_SIGNING_KEY
# The approved signing program, from an earlier release. Change both together, and
# with the KSCRIPT_REGISTRY_SIGNER_* variables: this command sets them to these. A
# signer from before kscript-rights-v1.json leaves the list of rights unsigned, and
# the release job then refuses once a release has had it.
# It is named in registry/signer.json, which the release job reads too.
pin=$(dirname "$0")/../registry/signer.json
pinned() { sed -n "s/^ *\"$1\": *\"\([^\"]*\)\",*$/\1/p" "$pin"; }
signer_tag=$(pinned tag)
signer_sums=$(pinned sumsSha256)
signer_linux=$(pinned linuxX64Sha256)

fail() { echo "publisher_key.sh: $*" >&2; exit 1; }
digest() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

[[ "$signer_tag" =~ ^catalog/[1-9][0-9]*[.][1-9][0-9]*$ && "$signer_sums" =~ ^[0-9a-f]{64}$ &&
    "$signer_linux" =~ ^[0-9a-f]{64}$ ]] || fail "registry/signer.json is missing or not valid. Nothing was changed."

replace=false vault=
while [[ $# -gt 0 ]]; do
    case "$1" in
        --replace) replace=true; shift ;;
        --1password) vault=${2:-}; [[ -n "$vault" && "$vault" != -* ]] || fail "--1password needs the name of a vault"; shift 2 ;;
        *) fail "usage: bash tools/publisher_key.sh [--replace] [--1password VAULT]" ;;
    esac
done
case "$(uname -s)" in Darwin) system=macos ;; Linux) system=linux ;; *) fail "run this on macOS or Linux" ;; esac
case "$(uname -m)" in arm64 | aarch64) cpu=arm64 ;; x86_64) cpu=x64 ;; *) fail "unsupported processor" ;; esac
command -v gh >/dev/null || fail "install the GitHub command line first: https://cli.github.com"
if [[ -n "$vault" ]]; then
    command -v op >/dev/null || fail "install the 1Password command line first: https://1password.com/downloads/command-line"
    op vault get "$vault" >/dev/null || fail "1Password did not open the vault $vault. Nothing was changed."
fi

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
    if $changing; then echo "publisher_key.sh: not finished. No library release can be signed until you run the same command again. ${keep:-}" >&2; fi
}
trap finish EXIT
gh release download "$signer_tag" -R "$libraries" --dir "$work" \
    --pattern SHA256SUMS --pattern "kscript-registry-$system-$cpu"
[[ "$(digest "$work/SHA256SUMS")" == "$signer_sums" ]] || fail "SHA256SUMS of $signer_tag is not the approved one"
listed() { awk -v name="$1" '$2 == name { print $1 }' "$work/SHA256SUMS"; }
[[ "$(listed kscript-registry-linux-x64)" == "$signer_linux" ]] || fail "registry/signer.json names another Linux program"
signer=$work/kscript-registry-$system-$cpu
[[ "$(digest "$signer")" == "$(listed "kscript-registry-$system-$cpu")" ]] || fail "the signing program does not match its digest"
chmod 700 "$signer"

seed=$(openssl rand -hex 32)
[[ "$seed" =~ ^[0-9a-f]{64}$ ]] || fail "could not make a random key"
public=$(KSCRIPT_REGISTRY_SIGNING_KEY=$seed "$signer" public-key)
[[ "$public" =~ ^[0-9a-f]{64}$ ]] || fail "could not derive the public key"

if [[ -n "$vault" ]]; then
    # The name holds the public key, so a copy that GitHub does not use can be told apart.
    title="KScript library signing key $public"
    keep="Delete a copy in 1Password whose name does not end with KSCRIPT_REGISTRY_PUBLIC_KEY."
    # From standard input, because arguments are visible to other programs.
    # Errors are hidden too: they could quote the input.
    printf '{"title":"%s","category":"SECURE_NOTE","fields":[{"id":"signing_key","label":"signing_key","type":"CONCEALED","value":"%s"},{"id":"public_key","label":"public_key","type":"STRING","value":"%s"}]}' \
        "$title" "$seed" "$public" | op item create --vault "$vault" - >/dev/null 2>&1 || fail "1Password did not save the key. GitHub was not changed."
    saved=$(op item get "$title" --vault "$vault" --fields label=signing_key --reveal 2>/dev/null) && [[ "$saved" == "$seed" ]] ||
        fail "the copy in 1Password is not the key. GitHub was not changed. $keep"
    unset saved
fi

changing=true
gh variable set KSCRIPT_REGISTRY_PUBLIC_KEY -R "$libraries" --body "$public"
gh variable set KSCRIPT_REGISTRY_SIGNER_TAG -R "$libraries" --body "$signer_tag"
gh variable set KSCRIPT_REGISTRY_SIGNER_SHA256 -R "$libraries" --body "$signer_linux"
gh variable set KSCRIPT_CATALOGUE_PUBLIC_KEY -R "$compiler" --body "$public"
# The key goes last: once it exists, everything that belongs to it does too.
# printf is part of the shell, so the key is in no command line.
printf %s "$seed" | gh secret set "$secret" -R "$libraries" --env "$environment"
changing=false
echo "Done. Public key: $public"
