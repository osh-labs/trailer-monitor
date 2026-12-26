#!/usr/bin/env bash
# Make a certificate signed by the authority of make_ca.sh.
#
#   make_cert.sh DIR server NAME    for the broker; valid for NAME and localhost
#   make_cert.sh DIR client NAME    for a client; NAME is its MQTT user
#
# DIR holds ca.pem and ca.key. Writes DIR/<kind>-NAME.pem and
# DIR/<kind>-NAME.key. DIR must be outside any git work tree.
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

[ $# -eq 3 ] || fail "usage: make_cert.sh DIR server|client NAME"
dir=$1 kind=$2 name=$3
LC_ALL=C
case $kind in
    server)
        [[ $name =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] \
            || fail "a server name may hold only letters, digits, . and -"
        usage=serverAuth
        names="subjectAltName = DNS:$name, DNS:localhost" ;;
    client)
        [[ $name =~ ^[A-Za-z0-9_-]+$ ]] \
            || fail "a client name may hold only letters, digits, _ and -"
        usage=clientAuth
        names= ;;
    *) fail "the kind must be server or client" ;;
esac
[ ${#name} -le 64 ] || fail "the name is longer than 64 characters"
[ -d "$dir" ] || fail "the folder does not exist"
refuse_git "$dir"
cd -- "$dir"
[ -f ca.pem ] && [ -f ca.key ] || fail "ca.pem or ca.key is missing; run make_ca.sh"
out=$kind-$name
for file in "$out.key" "$out.pem"; do
    [ ! -e "$file" ] || fail "$file exists already"
done

work=$(mktemp -d ./.tmp-XXXXXX)
trap 'rm -rf -- "$work"' EXIT
cat > "$work/cert.cnf" <<CNF
[req]
prompt = no
distinguished_name = name
[name]
CN = $name
[ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = $usage
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
$names
CNF
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$work/$out.key"
openssl req -new -sha256 -config "$work/cert.cnf" -key "$work/$out.key" -out "$work/cert.csr"
openssl x509 -req -sha256 -days 1825 -in "$work/cert.csr" -CA ca.pem -CAkey ca.key \
    -set_serial "0x$(openssl rand -hex 16)" \
    -extfile "$work/cert.cnf" -extensions ext -out "$work/$out.pem"
mv -- "$work/$out.key" "$work/$out.pem" .
echo "made $out.pem and $out.key"
