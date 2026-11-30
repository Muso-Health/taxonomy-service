"""The deploy scripts (scripts/deploy), run without touching any remote system: each runs in a
throwaway git repository holding a copy of scripts/deploy, with fake gcloud and curl on PATH.
Dry runs must call neither."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "scripts/deploy"
SCRIPTS = ("provision", "build", "deploy", "smoke")
CLIENT_ID = "99999999-8888-4777-8666-555555555555"
REGISTRY = "us-central1-docker.pkg.dev/musohealth/taxonomy-service/taxonomy-service"

FAKE = """#!/usr/bin/env python3
import json, os, sys
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
answers = json.loads(os.environ.get("FAKE_ANSWERS", "{}"))
name = os.path.basename(sys.argv[0])
args = " ".join(sys.argv[1:])
for needle, (out, code) in answers.get(name, {}).items():
    if needle in args:
        if name == "curl" and "-o" in sys.argv:
            target = sys.argv[sys.argv.index("-o") + 1]
            body, _, status = out.rpartition("|")
            if target != "/dev/null":
                open(target, "w").write(body)
            out = status
        sys.stdout.write(out)
        sys.exit(code)
sys.exit(97)
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(DEPLOY, repo / "scripts/deploy")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "copy"]):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True)
    return repo


def _config(tmp_path: Path, client_id: str) -> Path:
    """The committed test configuration with ENTRA_CLIENT_ID (filled by the operator, or
    not) replaced by `client_id`."""
    directory = tmp_path / "config"
    directory.mkdir()
    text = (DEPLOY / "config/test.env").read_text()
    text, count = re.subn(
        r'^ENTRA_CLIENT_ID=".*"$', f'ENTRA_CLIENT_ID="{client_id}"', text, flags=re.M
    )
    assert count == 1
    (directory / "test.env").write_text(text)
    return directory


@pytest.fixture
def config(tmp_path: Path) -> Path:
    """The committed test configuration with what the operator must set filled in."""
    return _config(tmp_path, CLIENT_ID)


def run(
    repo: Path,
    script: str,
    *args: str,
    config: Path | None = None,
    dry: bool = True,
    answers: dict[str, dict[str, tuple[str, int]]] | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    bin_dir = repo.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("gcloud", "curl"):
        (bin_dir / tool).write_text(FAKE)
        (bin_dir / tool).chmod(0o755)
    log = repo.parent / "calls.log"
    log.write_text("")
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(repo.parent),
        "FAKE_LOG": str(log),
        "FAKE_ANSWERS": json.dumps(answers or {}),
        "DRY_RUN": "1" if dry else "0",
    }
    if config is not None:
        env["DEPLOY_CONFIG_DIR"] = str(config)
    done = subprocess.run(
        ["bash", str(repo / f"scripts/deploy/{script}.sh"), *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    return done, calls


def head_tag(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "--short=12", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_needs_a_known_environment(repo: Path, config: Path, script: str) -> None:
    for args in ((), ("staging",), ("../etc",)):
        done, calls = run(repo, script, *args, config=config)
        assert done.returncode != 0
        assert "ERROR" in done.stderr
        assert calls == []


@pytest.mark.parametrize("script", SCRIPTS)
def test_a_dry_run_calls_nothing(repo: Path, config: Path, script: str) -> None:
    done, calls = run(repo, script, "test", config=config)
    assert done.returncode == 0, done.stderr
    assert calls == []
    assert "DRY RUN" in done.stdout


def test_provision_creates_the_account_roles_database_user_and_empty_secrets(
    repo: Path, config: Path
) -> None:
    done, _ = run(repo, "provision", "test", config=config)
    out = done.stdout
    account = "taxonomy-service-test-run@musohealth.iam.gserviceaccount.com"
    assert "gcloud iam service-accounts create taxonomy-service-test-run" in out
    assert f"--member=serviceAccount:{account} --role=roles/cloudsql.client" in out
    assert "gcloud sql databases create taxonomy_test --instance=test" in out
    assert "gcloud sql users create taxonomy_test --instance=test" in out
    for secret in (
        "taxonomy-service-test-db-password",
        "taxonomy-service-test-catalog-service-key",
        "taxonomy-service-test-read-key",
    ):
        assert f"gcloud secrets create {secret}" in out
        assert re.search(
            rf"gcloud secrets add-iam-policy-binding {secret} .*"
            "--role=roles/secretmanager.secretAccessor",
            out,
        )
    assert "gcloud artifacts repositories create taxonomy-service" in out


def test_provision_never_sets_a_secret_value_or_a_password(repo: Path, config: Path) -> None:
    done, _ = run(repo, "provision", "test", config=config)
    for forbidden in ("versions add", "--data-file", "--password", "set-password"):
        assert forbidden not in done.stdout
    # Secret access is granted per secret, never on the whole project.
    assert not re.search(r"projects add-iam-policy-binding .*secretAccessor", done.stdout)


def test_provision_keeps_what_exists(repo: Path, config: Path) -> None:
    exists = ("", 0)
    done, calls = run(
        repo,
        "provision",
        "test",
        config=config,
        dry=False,
        answers={
            "gcloud": {
                "describe": exists,
                "users list": ("postgres\ntaxonomy_test\n", 0),
                "add-iam-policy-binding": ("", 0),
            }
        },
    )
    assert done.returncode == 0, done.stderr
    verbs = [" ".join(c[1:4]) for c in calls]
    assert not [v for v in verbs if " create" in v], verbs


def test_build_tags_the_image_with_the_commit(repo: Path, config: Path) -> None:
    done, _ = run(repo, "build", "test", config=config)
    tag = head_tag(repo)
    assert len(tag) == 12
    assert f"gcloud builds submit {repo} --tag={REGISTRY}:{tag} --project=musohealth" in done.stdout


def test_build_refuses_a_dirty_tree(repo: Path, config: Path) -> None:
    (repo / "untracked.txt").write_text("x")
    done, calls = run(repo, "build", "test", config=config)
    assert done.returncode != 0
    assert "uncommitted or untracked" in done.stderr
    assert calls == []


def test_deploy_migrates_then_deploys_then_routes_all_traffic(repo: Path, config: Path) -> None:
    done, _ = run(repo, "deploy", "test", config=config)
    out = done.stdout
    image = f"{REGISTRY}:{head_tag(repo)}"
    job = out.index("gcloud run jobs deploy taxonomy-service-test-migrate")
    execute = out.index("gcloud run jobs execute taxonomy-service-test-migrate")
    deploy = out.index("gcloud run deploy taxonomy-service-test")
    traffic = out.index("gcloud run services update-traffic taxonomy-service-test --to-latest")
    assert job < execute < deploy < traffic
    assert "--command=python --args=-m,migrate" in out
    assert "--wait" in out[execute:deploy]
    service = out[deploy:traffic]
    assert f"--image={image}" in service
    assert (
        "--service-account=taxonomy-service-test-run@musohealth.iam.gserviceaccount.com" in service
    )
    assert "--add-cloudsql-instances=musohealth:us-central1:test" in service
    assert (
        "--set-secrets=TAXONOMY_DB_PASSWORD=taxonomy-service-test-db-password:1,"
        "TAXONOMY_CATALOG_SERVICE_KEY=taxonomy-service-test-catalog-service-key:1,"
        "TAXONOMY_SERVICE_READ_KEY=taxonomy-service-test-read-key:1"
    ) in service
    assert "--startup-probe=httpGet.path=/health," in service
    assert "--liveness-probe=httpGet.path=/health," in service


def test_deploy_writes_every_non_secret_setting(repo: Path, config: Path) -> None:
    done, _ = run(repo, "deploy", "test", config=config)
    service_env = done.stdout[done.stdout.index("Deploy taxonomy-service-test") :]
    for line in (
        "TAXONOMY_AUTH_MODE: 'entra'",
        "TAXONOMY_MEMBERSHIP_PROVIDER: 'catalog'",
        "TAXONOMY_ENTRA_TENANT_ID: '54f70170-aa34-45ae-8315-0fa0d17d916e'",
        f"TAXONOMY_ENTRA_CLIENT_ID: '{CLIENT_ID}'",
        "TAXONOMY_ENTRA_REQUIRED_SCOPE: 'access_as_user'",
        "TAXONOMY_CORS_ALLOWED_ORIGINS: 'https://data-catalog.test.musohealth.app'",
        "TAXONOMY_CATALOG_URL: '<URL of data-catalog-engine-test>'",
        "TAXONOMY_CLOUDSQL_INSTANCE: 'musohealth:us-central1:test'",
        "TAXONOMY_DB_NAME: 'taxonomy_test'",
        "TAXONOMY_DB_USER: 'taxonomy_test'",
    ):
        assert line in service_env
    assert "TAXONOMY_DB_PASSWORD:" not in done.stdout
    assert "TAXONOMY_CATALOG_SERVICE_KEY:" not in done.stdout


def test_an_explicit_catalog_url_is_used_as_is(repo: Path, config: Path) -> None:
    path = config / "test.env"
    path.write_text(
        path.read_text().replace('CATALOG_URL=""', 'CATALOG_URL="https://catalog.example"')
    )
    done, _ = run(repo, "deploy", "test", config=config)
    assert "TAXONOMY_CATALOG_URL: 'https://catalog.example'" in done.stdout
    assert "run services describe data-catalog-engine-test" not in done.stdout


def test_deploy_waits_for_the_operator_to_set_the_client_id(repo: Path, tmp_path: Path) -> None:
    unset = _config(tmp_path, "")
    done, calls = run(repo, "deploy", "test", config=unset)
    assert done.returncode != 0
    assert "ENTRA_CLIENT_ID is empty (OPERATOR MUST SET" in done.stderr
    assert calls == []
    # Provisioning and building do not need it.
    assert run(repo, "provision", "test", config=unset)[0].returncode == 0


def test_no_secret_value_is_committed() -> None:
    text = (DEPLOY / "config/test.env").read_text()
    assignments = dict(re.findall(r'^([A-Z_]+)="(.*)"$', text, flags=re.M))
    for name, value in assignments.items():
        if name.startswith("SECRET_"):
            assert name.endswith("_VERSION") or value.startswith("taxonomy-service-test-"), name
    # A password or key is only ever named (a SECRET_* reference), never assigned.
    for name in assignments:
        if "PASSWORD" in name or "KEY" in name:
            assert name.startswith("SECRET_"), name


SERVICE_JSON = json.dumps(
    {
        "spec": {
            "template": {
                "spec": {
                    "containers": [
                        {
                            "env": [
                                {"name": "TAXONOMY_AUTH_MODE", "value": "entra"},
                                {"name": "TAXONOMY_CATALOG_URL", "value": "https://cat.run.app"},
                                {
                                    "name": "TAXONOMY_CATALOG_SERVICE_KEY",
                                    "valueFrom": {
                                        "secretKeyRef": {
                                            "name": "taxonomy-service-test-catalog-service-key",
                                            "key": "1",
                                        }
                                    },
                                },
                            ]
                        }
                    ]
                }
            }
        }
    }
)


def smoke(
    repo: Path, config: Path, health: str, write: str, service: str = "|401"
) -> subprocess.CompletedProcess[str]:
    done, _ = run(
        repo,
        "smoke",
        "test",
        config=config,
        dry=False,
        answers={
            "gcloud": {
                "--format=json": (SERVICE_JSON, 0),
                "value(status.url)": ("https://tax.run.app", 0),
            },
            "curl": {"POST": (write, 0), "/health": (health, 0), "/service/": (service, 0)},
        },
    )
    return done


def test_smoke_passes_on_health_200_and_anonymous_write_401(repo: Path, config: Path) -> None:
    done = smoke(repo, config, '{"status":"ok","version":"0.1.0"}|200', "|401")
    assert done.returncode == 0, done.stderr
    assert "endpoint https://tax.run.app" in done.stdout
    assert "TAXONOMY_CATALOG_URL = https://cat.run.app" in done.stdout
    assert (
        "TAXONOMY_CATALOG_SERVICE_KEY <- secret taxonomy-service-test-catalog-service-key:1"
        in done.stdout
    )
    assert "PASSED" in done.stdout


@pytest.mark.parametrize(
    ("health", "write", "message"),
    [
        ('{"status":"ok"}|503', "|401", "expected 200"),
        ('{"status":"ok"}|200', "|201", "expected 401"),
        ('{"status":"down"}|200', "|401", "status ok"),
    ],
)
def test_smoke_fails_loudly(
    repo: Path, config: Path, health: str, write: str, message: str
) -> None:
    done = smoke(repo, config, health, write)
    assert done.returncode != 0
    assert message in done.stderr


@pytest.mark.parametrize("answer", ['{"terms":[]}|200', "|404", "|500"])
def test_smoke_fails_when_a_service_read_answers_without_the_key(
    repo: Path, config: Path, answer: str
) -> None:
    done = smoke(repo, config, '{"status":"ok"}|200', "|401", service=answer)
    assert done.returncode != 0
    assert "a service read without the key answered" in done.stderr


def test_smoke_reads_a_service_route_without_any_key(repo: Path, config: Path) -> None:
    done, calls = run(
        repo,
        "smoke",
        "test",
        config=config,
        dry=False,
        answers={
            "gcloud": {
                "--format=json": (SERVICE_JSON, 0),
                "value(status.url)": ("https://tax.run.app", 0),
            },
            "curl": {
                "POST": ("|401", 0),
                "/health": ('{"status":"ok"}|200', 0),
                "/service/": ("|401", 0),
            },
        },
    )
    assert done.returncode == 0, done.stderr
    [service] = [c for c in calls if c[0] == "curl" and any("/service/" in a for a in c)]
    assert not any("api-key" in a.lower() for a in service)
    assert "https://tax.run.app/service/taxonomies/" in " ".join(service)


# release.sh: build, deploy, smoke, in order, stopping at the first failure.

STUB = """#!/usr/bin/env bash
echo "$(basename "$0" .sh) $*" >> "${STEPS_LOG}"
exit "${FAIL_CODE:-0}"
"""


def _release(
    repo: Path, *args: str, fail: dict[str, int] | None = None
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """release.sh over stub steps that record their arguments; `fail`: step -> exit code."""
    log = repo.parent / "steps.log"
    log.write_text("")
    for step in ("build", "deploy", "smoke", "provision", "seed"):
        code = (fail or {}).get(step, 0)
        script = repo / f"scripts/deploy/{step}.sh"
        script.write_text(STUB.replace("${FAIL_CODE:-0}", str(code)))
    done = subprocess.run(
        ["bash", str(repo / "scripts/deploy/release.sh"), *args],
        cwd=repo,
        env={"PATH": os.environ["PATH"], "STEPS_LOG": str(log)},
        capture_output=True,
        text=True,
    )
    return done, log.read_text().splitlines()


def test_release_runs_build_deploy_smoke_in_order(repo: Path) -> None:
    done, steps = _release(repo, "test")
    assert done.returncode == 0, done.stderr
    assert steps == ["build test", "deploy test", "smoke test"]
    banners = [line for line in done.stdout.splitlines() if "release" in line.lower()]
    assert any("build.sh test" in line for line in banners), done.stdout
    assert done.stdout.index("deploy.sh test") < done.stdout.index("smoke.sh test")


@pytest.mark.parametrize(
    ("failing", "ran"),
    [
        ("build", ["build test"]),
        ("deploy", ["build test", "deploy test"]),
        ("smoke", ["build test", "deploy test", "smoke test"]),
    ],
)
def test_release_stops_at_the_first_failing_step(repo: Path, failing: str, ran: list[str]) -> None:
    done, steps = _release(repo, "test", fail={failing: 3})
    assert done.returncode == 3
    assert steps == ran
    assert f"{failing}.sh failed" in done.stderr
    after = ["build", "deploy", "smoke"][len(ran) :]
    if after:
        assert all(f"{s}.sh" in done.stderr for s in after), done.stderr
        assert "not run" in done.stderr


def test_release_needs_exactly_one_environment(repo: Path) -> None:
    for args in ((), ("test", "extra")):
        done, steps = _release(repo, *args)
        assert done.returncode != 0
        assert "ERROR" in done.stderr
        assert steps == []


def test_release_keeps_provision_and_seed_out() -> None:
    text = (DEPLOY / "release.sh").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "provision" not in code and "seed" not in code


def test_a_dry_run_release_runs_the_real_steps_and_calls_nothing(repo: Path, config: Path) -> None:
    done, calls = run(repo, "release", "test", config=config)
    assert done.returncode == 0, done.stderr
    assert calls == []
    assert done.stdout.count("DRY RUN") >= 3
