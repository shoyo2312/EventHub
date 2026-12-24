#!/usr/bin/env bash
# Deploys one commit of main: check it out, migrate, then replace one container at a time.
# The key GitHub Actions holds can run only this (see authorized_keys); its argument is the commit.
set -euo pipefail

ready() { # ready <service>: it reaches the database. Docker's health check only asks if it is alive.
  docker compose exec -T "$1" python -c \
    "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/ready', timeout=5)"
}

# start <commit> [migrate]: run that commit's containers, one after the other.
# Always --no-deps: without it, Compose also restarts PostgreSQL and Redis when their settings
# changed, while customers are buying. Those are applied by hand: docker compose up -d <service>.
start() {
  export TAG="$1"
  git checkout --quiet --detach "$TAG" || return 1
  # That commit's own list: going back to one with fewer copies of the API must not ask for more.
  local services=() service
  while read -r service; do services+=("$service"); done \
    < <(sed -nE 's/^  ((api|web)_[a-z]+):.*/\1/p' compose.prod.yml; echo worker)
  docker compose pull --quiet "${services[@]}" || return 1
  if [[ "${2:-}" == migrate ]]; then
    docker compose run --rm --no-deps migrate || return 1
  fi
  for service in "${services[@]}"; do
    docker compose up -d --no-deps --wait --wait-timeout 60 "$service" || return 1
    if [[ "$service" == api_* ]] && ! ready "$service"; then
      docker compose stop "$service" # or nginx keeps sending it half the customers
      return 1
    fi
  done
  docker compose up -d --no-deps nginx || return 1
  # Picks up a changed config. A broken one is refused and the old one keeps running.
  docker compose exec -T nginx nginx -c /etc/nginx/eventhub/nginx.conf -s reload || return 1
}

main() {
  cd "$(dirname "$0")/.."
  export COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yml}"
  local commit="${SSH_ORIGINAL_COMMAND:-${1:-}}" previous
  if [[ ! "$commit" =~ ^[0-9a-f]{40}$ ]]; then
    echo "usage: deploy.sh <full commit sha>" >&2
    exit 2
  fi
  exec 9> .deploy.lock
  flock -n 9 || { echo "another deploy is running" >&2; exit 3; }
  previous=$(cat .release 2> /dev/null || true)

  git fetch --quiet origin
  # So a stolen key cannot run code that nobody reviewed, from some other branch.
  if ! git merge-base --is-ancestor "$commit" origin/main 2> /dev/null; then
    echo "$commit is not on main" >&2
    exit 2
  fi
  local migrate=migrate
  # Going back to an older commit: the database is ahead of it, and its Alembic would refuse.
  if [[ -n "$previous" ]] && git merge-base --is-ancestor "$commit" "$previous"; then
    migrate=""
  fi
  if start "$commit" "$migrate"; then
    echo "$commit" > .release
    # Only EventHub's: other projects may share this server's Docker.
    docker image prune -af --filter "until=168h" \
      --filter "label=org.opencontainers.image.title=eventhub" > /dev/null || true
    echo "deployed $commit"
    return
  fi
  echo "$commit did not come up" >&2
  if [[ -n "$previous" ]]; then
    # No migration: the database is ahead of the old code, which expand/contract allows.
    echo "going back to $previous" >&2
    start "$previous" || echo "$previous did not come up either: look at the server now" >&2
  fi
  exit 1
}

main "$@"; exit # bash has read the whole file by now, so git may replace it
