#!/usr/bin/env bash
# Make the private certificate authority.
#
#   make_ca.sh DIR
#
# Writes DIR/ca.pem, which every party gets, and DIR/ca.key, which stays off
# the server and off the trailer. DIR must be outside any git work tree.
set -euo pipefail
umask 077

fail() { echo "error: $*" >&2; exit 1; }

# Fail if the folder $1, or one above it, holds a git repository.
refuse_git() {
    local at
    at=$(cd -- "$1" && pwd -P)
    while :; do
        [ ! -e "$at/.git" ] || fail "the folder is inside a git work tree"
        [ "$at" != / ] || return 0
        at=$(dirname -- "$at")
    done
}

[ $# -eq 1 ] && [ -n "$1" ] || fail "usage: make_ca.sh DIR"
dir=$1
# Check the nearest existing folder first, so that a refusal creates nothing.
near=$dir
while [ ! -d "$near" ]; do near=$(dirname -- "$near"); done
refuse_git "$near"
mkdir -p -- "$dir"
refuse_git "$dir"
cd -- "$dir"
for file in ca.key ca.pem; do
    [ ! -e "$file" ] || fail "$file exists already"
done

work=$(mktemp -d ./.tmp-XXXXXX)
trap 'rm -rf -- "$work"' EXIT
cat > "$work/ca.cnf" <<'CNF'
[req]
prompt = no
distinguished_name = name
x509_extensions = ext
[name]
CN = trailer-monitor-ca
[ext]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
CNF
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$work/ca.key"
openssl req -new -x509 -sha256 -days 3650 -config "$work/ca.cnf" \
    -key "$work/ca.key" -out "$work/ca.pem"
mv -- "$work/ca.key" "$work/ca.pem" .
echo "made ca.pem and ca.key; keep ca.key off the server"
