#!/usr/bin/env bash
set -Eeuo pipefail

PATH=/usr/sbin:/usr/bin:/sbin:/bin
readonly REPO=/home/hermes/projects/gear-hound
readonly DEPLOY_DIR=/etc/gear-hound
readonly DEPLOY_COMMAND=/usr/local/sbin/deploy-gear-hound
readonly SUDOERS_FILE=/etc/sudoers.d/gear-hound-deploy

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "run this installer as root"
[[ $# -eq 0 ]] || fail "this installer does not accept arguments"

for file in \
    "$REPO/Dockerfile" \
    "$REPO/compose.yaml" \
    "$REPO/.env.deploy" \
    "$REPO/ops/deploy-gear-hound" \
    "$REPO/ops/gear-hound-deploy.sudoers"; do
    [[ -f "$file" ]] || fail "required file is missing: $file"
done

/usr/bin/bash -n "$REPO/ops/deploy-gear-hound"
/usr/bin/bash -n "$REPO/ops/install-deployer.sh"
/usr/bin/grep -q '^GEAR_HOUND_BASIC_AUTH=' "$REPO/.env.deploy" || fail ".env.deploy lacks GEAR_HOUND_BASIC_AUTH"

sudoers_tmp=$(/usr/bin/mktemp)
trap '/usr/bin/rm -f "$sudoers_tmp"' EXIT
/usr/bin/install -m 0440 -o root -g root "$REPO/ops/gear-hound-deploy.sudoers" "$sudoers_tmp"
/usr/sbin/visudo -cf "$sudoers_tmp" >/dev/null

/usr/bin/install -d -m 0750 -o root -g root "$DEPLOY_DIR"
/usr/bin/install -m 0644 -o root -g root "$REPO/Dockerfile" "$DEPLOY_DIR/Dockerfile"
/usr/bin/install -m 0644 -o root -g root "$REPO/compose.yaml" "$DEPLOY_DIR/compose.yaml"
/usr/bin/install -m 0600 -o root -g root "$REPO/.env.deploy" "$DEPLOY_DIR/deploy.env"
/usr/bin/install -m 0755 -o root -g root "$REPO/ops/deploy-gear-hound" "$DEPLOY_COMMAND"

(
    cd "$REPO"
    /usr/bin/sha256sum Dockerfile compose.yaml
) > "$DEPLOY_DIR/approved-infrastructure.sha256"
/usr/bin/chown root:root "$DEPLOY_DIR/approved-infrastructure.sha256"
/usr/bin/chmod 0644 "$DEPLOY_DIR/approved-infrastructure.sha256"

/usr/bin/install -m 0440 -o root -g root "$sudoers_tmp" "$SUDOERS_FILE"
/usr/sbin/visudo -cf "$SUDOERS_FILE" >/dev/null

printf '%s\n' 'Restricted Gear Hound deployer installed.'
printf '%s\n' 'The hermes account may now run only:'
printf '%s\n' '  sudo -n /usr/local/sbin/deploy-gear-hound'
printf '%s\n' 'General sudo and Docker access remain disabled.'
