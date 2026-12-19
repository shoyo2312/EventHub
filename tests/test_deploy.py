"""ops/deploy.sh, run on a real git repository with a `docker` that only writes down its calls."""

import os
import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "ops/deploy.sh"
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    **{f"GIT_{who}_{what}": "t@t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
}


class Server:
    """A server whose origin has two commits on main, and one on a branch nobody merged."""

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
        self.git("add", ".", cwd=origin)
        self.old, self.new = self.commit(origin), self.commit(origin)
        self.git("checkout", "-q", "-b", "unreviewed", cwd=origin)
        self.unreviewed = self.commit(origin)
        self.git("clone", "-q", str(origin), str(self.repo), cwd=tmp)

    def git(self, *args, cwd):
        run = subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        )
        return run.stdout.strip()

    def commit(self, cwd):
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
            r"^(\w+) compose (?:up|run|exec) .*?(migrate|api_a|api_b|worker|reload)$",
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
    return [f"{tag} api_a", f"{tag} api_b", f"{tag} worker", f"{tag} reload"]


def test_migrates_then_replaces_one_container_at_a_time(server):
    assert server.deploy(server.old).returncode == 0
    r = server.deploy(server.new)
    assert (r.returncode, server.release) == (0, server.new), r.stderr
    assert server.steps == ["new migrate", *replaced("new")]
    assert server.git("rev-parse", "HEAD", cwd=server.repo) == server.new


@pytest.mark.parametrize(
    "broken", ["pull", "run .* migrate", "up .* api_a", "exec .*api_a", "up .* worker", "reload"]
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
    assert not any(step.endswith(("api_b", "worker")) for step in server.steps)
    assert server.calls.read_text().splitlines()[-1] == f"{server.old} compose stop api_a"
    assert "look at the server" in r.stderr


def test_never_touches_the_database_or_redis(server):
    """Compose restarts whatever a command depends on if its settings changed, under load."""
    server.deploy(server.new)
    starting = re.findall(r"^\w+ compose (?:up|run) .*$", server.calls.read_text(), re.M)
    assert len(starting) == 5
    assert all("--no-deps" in command for command in starting), starting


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
    assert f"LABEL {title[1]}\n" in (SCRIPT.parents[1] / "Dockerfile").read_text()
