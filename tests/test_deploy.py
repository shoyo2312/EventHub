"""ops/deploy.sh, run on a real git repository with a `docker` that only writes down its calls."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "ops/deploy.sh"
SERVICES = {"old": ["api_a", "api_b"], "new": ["api_a", "api_b", "api_c", "web_a", "web_b"]}
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    **{f"GIT_{who}_{what}": "t@t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
}


class Server:
    """A server whose origin has two commits on main, and one on a branch nobody merged. The new
    commit runs one more copy of the API than the old one, and the website."""

    def __init__(self, tmp: Path):
        self.calls, self.repo, bin_ = tmp / "calls", tmp / "srv", tmp / "bin"
        bin_.mkdir()
        fakes = {
            # Fails on the calls that match $FAIL.
            "docker": f'echo "$TAG $*" >> {self.calls}\n! grep -qE "${{FAIL:-^$}}" <<< "$TAG $*"',
            "flock": 'exit "${LOCKED:-0}"',
        }
        for name, body in fakes.items():
            (bin_ / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
            (bin_ / name).chmod(0o755)
        self.env = os.environ | GIT_ENV | {"PATH": f"{bin_}:{os.environ['PATH']}"}

        origin = tmp / "origin"
        (origin / "ops").mkdir(parents=True)
        (origin / "ops/deploy.sh").write_text(SCRIPT.read_text())
        (origin / "ops/deploy.sh").chmod(0o755)
        self.git("init", "-q", "-b", "main", cwd=origin)
        self.old = self.commit(origin, SERVICES["old"])
        self.new = self.commit(origin, SERVICES["new"])
        self.git("checkout", "-q", "-b", "unreviewed", cwd=origin)
        self.unreviewed = self.commit(origin, SERVICES["new"])
        self.git("clone", "-q", str(origin), str(self.repo), cwd=tmp)

    def git(self, *args, cwd):
        run = subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        )
        return run.stdout.strip()

    def commit(self, cwd, api):
        services = "".join(f"  {name}: *app\n" for name in (*api, "worker"))
        (cwd / "compose.prod.yml").write_text(f"services:\n{services}")
        self.git("add", ".", cwd=cwd)
        self.git("commit", "-q", "--allow-empty", "-m", "x", cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def deploy(self, command, **env):
        """As sshd runs it: what the client typed arrives in SSH_ORIGINAL_COMMAND."""
        self.calls.write_text("")
        return subprocess.run(
            [self.repo / "ops/deploy.sh"],
            env=self.env | {"SSH_ORIGINAL_COMMAND": command} | env,
            capture_output=True,
            text=True,
        )

    @property
    def steps(self):
        """What was migrated and which containers were replaced, in order."""
        found = re.findall(
            r"^(\w+) compose (?:up|run|exec) .*?(migrate|(?:api|web)_[a-z]|worker|reload)$",
            self.calls.read_text(),
            re.M,
        )
        return [f"{ {self.old: 'old', self.new: 'new'}[tag] } {what}" for tag, what in found]

    @property
    def release(self):
        path = self.repo / ".release"
        return path.read_text().strip() if path.exists() else None


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def replaced(tag):
    return [f"{tag} {what}" for what in (*SERVICES[tag], "worker", "reload")]


def test_migrates_then_replaces_one_container_at_a_time(server):
    assert server.deploy(server.old).returncode == 0
    r = server.deploy(server.new)
    assert (r.returncode, server.release) == (0, server.new), r.stderr
    assert server.steps == ["new migrate", *replaced("new")]
    assert server.git("rev-parse", "HEAD", cwd=server.repo) == server.new


@pytest.mark.parametrize(
    "broken",
    [
        "pull",
        "run .* migrate",
        "up .* api_a",
        "exec .*api_a",
        "up .* web_a",
        "up .* worker",
        "reload",
    ],
)
def test_a_release_that_fails_is_replaced_by_the_previous_one(server, broken):
    server.deploy(server.old)
    r = server.deploy(server.new, FAIL=f"{server.new} .*{broken}")
    assert (r.returncode, server.release) == (1, server.old)
    # Never migrating back: the older commit does not know the newer revisions.
    assert server.steps[-4:] == replaced("old")
    assert "old migrate" not in server.steps
    assert server.git("rev-parse", "HEAD", cwd=server.repo) == server.old


def test_an_instance_that_cannot_reach_the_database_is_stopped(server):
    """It is alive, so nginx would keep sending it half the customers. The other one serves all."""
    server.deploy(server.old)
    r = server.deploy(server.new, FAIL="exec .*api_a .*/health/ready")  # the old release too
    assert (r.returncode, server.release) == (1, server.old)
    assert not any(step.endswith(("api_b", "api_c", "worker")) for step in server.steps)
    assert server.calls.read_text().splitlines()[-1] == f"{server.old} compose stop api_a"
    assert "look at the server" in r.stderr


def test_never_touches_the_database_or_redis(server):
    """Compose restarts whatever a command depends on if its settings changed, under load."""
    server.deploy(server.new)
    starting = re.findall(r"^\w+ compose (?:up|run) .*$", server.calls.read_text(), re.M)
    assert len(starting) == 8
    assert all("--no-deps" in command for command in starting), starting


def test_every_copy_gets_customers_and_is_watched():
    """nginx and Alloy list the copies too: one left out would sit idle, or fail unseen."""

    def copies(path, pattern):
        return re.findall(pattern, (ROOT / path).read_text(), re.M)

    api = copies("compose.prod.yml", r"^  (api_[a-z]+):")
    assert len(api) >= 2, "one copy cannot be replaced without dropping requests"
    assert (
        copies("ops/nginx/nginx.conf", r"^ +server (api_[a-z]+):8000 resolve max_fails=1 ") == api
    )
    assert copies("ops/nginx/nginx.conf", r"^ +server (api_[a-z]+):8000 .* backup;") == api
    assert copies("ops/alloy/config.alloy", r'"(api_[a-z]+):8000"') == api
    web = copies("compose.prod.yml", r"^  (web_[a-z]+):")
    assert len(web) >= 2, "one copy cannot be replaced without taking the website away"
    assert (
        copies("ops/nginx/nginx.conf", r"^ +server (web_[a-z]+):8080 resolve max_fails=1 ") == web
    )


def test_no_service_can_take_over_the_server():
    """docker.sock is root on the server, mounted :ro or not, and / holds every .env file."""
    services = yaml.safe_load((ROOT / "compose.prod.yml").read_text())["services"]
    mounts = {
        (name, volume.split(":")[0])
        for name, service in services.items()
        for volume in service.get("volumes", [])
    }
    assert {name for name, path in mounts if "docker.sock" in path} == {"docker_api"}
    assert not [name for name, path in mounts if path in ("/", "/etc", "/root", "/home", "/srv")]
    for name, service in services.items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert "privileged" not in service and "ports" not in service, name


def test_the_stack_starts_on_a_server_that_misses_a_new_setting():
    """Compose refuses every command, a deploy too, while one `${NAME:?}` has no value. A setting
    added later must have a default until every server has it."""
    compose = (ROOT / "compose.prod.yml").read_text()
    needed = {"IMAGE_OWNER", "TAG", "TUNNEL_TOKEN", "MIGRATE_DATABASE_URL"}
    assert set(re.findall(r"\$\{(\w+):\?\}", compose)) == needed
    assert "--requirepass" in compose and "${REDIS_PASSWORD:-}" in compose


def test_images_of_others_are_pinned_by_digest():
    """A tag can be moved to other content. Ours are built from this repository."""
    services = yaml.safe_load((ROOT / "compose.prod.yml").read_text())["services"]
    images = {name: service["image"] for name, service in services.items()}
    loose = {n for n, i in images.items() if not re.fullmatch(r"\S+:\S+@sha256:[0-9a-f]{64}", i)}
    ours = {n for n, i in images.items() if i.startswith(("ghcr.io/${IMAGE_OWNER", "eventhub-"))}
    assert loose == ours, loose ^ ours


def test_actions_of_others_are_pinned_by_commit():
    """They see the deploy key, and a tag can be moved to other code."""
    workflows = "".join(p.read_text() for p in (ROOT / ".github/workflows").glob("*.yml"))
    used = re.findall(r"uses: (?!\./)(\S+)", workflows)
    assert used and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action) for action in used), used


def test_a_copy_of_the_api_may_open_more_files_than_docker_allows_by_default():
    """At 1,024, uvicorn closes waiting connections, up to 2,000 at a time (roadmap 6.2)."""
    compose = (ROOT / "compose.prod.yml").read_text()
    [api] = re.findall(r"^  api_a: &api\n((?: {4}.*\n)+)", compose, re.M)
    limits = re.findall(r"^    ulimits: \{ nofile: (\d+) \}", api, re.M)
    assert limits and int(limits[0]) >= 8192


def test_going_back_to_an_older_commit_does_not_migrate(server):
    server.deploy(server.new)
    assert server.deploy(server.old).returncode == 0
    assert (server.steps, server.release) == (replaced("old"), server.old)


def test_only_commits_on_main_are_deployed(server):
    server.deploy(server.old)
    short = server.new[:12]
    for command in ("", "cat /etc/passwd", short, f"{server.new}; id", "0" * 40, server.unreviewed):
        r = server.deploy(command)
        assert r.returncode == 2, command
        assert not server.calls.read_text(), command
    assert server.release == server.old


def test_two_deploys_never_run_at_once(server):
    r = server.deploy(server.new, LOCKED="1")
    assert (r.returncode, server.calls.read_text()) == (3, "")


def test_cleaning_up_touches_only_eventhub_images(server):
    server.deploy(server.new)
    [prune] = [line for line in server.calls.read_text().splitlines() if "prune" in line]
    title = re.search(r"label=(\S+)", prune)
    assert title, "would delete the unused images of everything else on the server"
    for dockerfile in ("Dockerfile", "web/Dockerfile"):
        assert f"LABEL {title[1]}\n" in (ROOT / dockerfile).read_text()


def test_the_public_log_of_a_deploy_does_not_name_the_server():
    """The repository is public, so are its workflow logs, and GitHub blanks out only secrets."""
    release = (ROOT / ".github/workflows/release.yml").read_text()
    for name in ("DEPLOY_TARGET", "DEPLOY_KNOWN_HOSTS", "PUBLIC_URL"):
        assert f"secrets.{name}" in release
        assert f"vars.{name}" not in release
