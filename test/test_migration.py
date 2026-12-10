"""Exercise the shipped migration scripts with stopped, independently named Compose projects."""

import io
import json
import os
import shutil
import socket
import subprocess
import tarfile
import uuid
from pathlib import Path

import pytest


@pytest.mark.skipif(os.getenv("PARSEHUB_TEST_MIGRATION") != "1", reason="opt-in Compose integration")
def test_stopped_project_wal_backup_and_restore(tmp_path):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    outputs = tmp_path / "archives"
    outputs.mkdir()
    (source / "scripts").mkdir(parents=True)
    shutil.copy2(scripts / "migrate-deploy.sh", source / "scripts")
    compose = source / "compose.prod.yaml"
    compose.write_text(
        """services:
  parsehub-api:
    image: python:3.11-bookworm
    environment:
      PARSEHUB_ADMIN_DB_PATH: /data/custom/db.sqlite
    command:
      - sh
      - -c
      - >-
        mkdir -p /tmp/www/health && echo ok > /tmp/www/health/ready &&
        exec python -m http.server 8000 --directory /tmp/www
    ports: ["127.0.0.1:${PARSEHUB_PORT:-8000}:8000"]
    volumes: [admin-data:/data]
volumes:
  admin-data:
"""
    )

    def free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return str(sock.getsockname()[1])

    source_port = free_port()
    published_port = free_port()
    (source / "marker").write_text("new source")
    (source / "marker").chmod(0o644)

    prefix = "ph-migration-" + uuid.uuid4().hex[:12]
    projects = [prefix + suffix for suffix in ("-other", "-source", "-target")]

    (source / ".env").write_text(f"COMPOSE_PROJECT_NAME={projects[0]}\nPARSEHUB_PORT={source_port}\n")

    def compose_cmd(project, *args):
        return ["docker", "compose", "-p", project, "-f", str(compose), *args]

    init = """
import os, sqlite3, sys
from pathlib import Path
p = Path(os.environ["PARSEHUB_ADMIN_DB_PATH"])
p.parent.mkdir(exist_ok=True)
db = sqlite3.connect(p)
db.execute("PRAGMA journal_mode=WAL")
db.execute("CREATE TABLE marker(value TEXT)")
db.execute("INSERT INTO marker VALUES (?)", (sys.argv[1],))
db.commit()
assert Path(str(p) + "-wal").stat().st_size > 0
os._exit(0)
"""
    try:
        for project in projects:
            subprocess.run(
                compose_cmd(project, "run", "--rm", "-T", "parsehub-api", "python", "-c", init, project), check=True
            )
        subprocess.run(
            ["sh", str(scripts / "migrate-backup.sh")],
            env={
                **os.environ,
                "APP_DIR": str(source),
                "OUT_DIR": str(outputs),
                "COMPOSE_PROJECT_NAME": projects[1],
                "PARSEHUB_PORT": published_port,
            },
            check=True,
        )
        (archive,) = outputs.glob("parsehub-migrate-*.tar.gz")
        destination.mkdir()
        (destination / "marker").write_text("original source")
        (destination / compose.name).write_text("# original compose\n" + compose.read_text())
        (destination / ".env").write_text(f"COMPOSE_PROJECT_NAME={projects[2]}\nPARSEHUB_PORT={free_port()}\n")
        original = {f.name: f.read_bytes() for f in destination.iterdir()}

        def restore(package, *args):
            env = dict(os.environ)
            env.pop("COMPOSE_PROJECT_NAME", None)
            return subprocess.run(
                ["sh", str(scripts / "migrate-deploy.sh"), "--archive", str(package), "--dir", str(destination), *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=100,
            )

        def rejected(package, message, *args):
            result = restore(package, *args)
            assert result.returncode != 0 and message in result.stderr, (result.stdout, result.stderr)
            assert {f.name: f.read_bytes() for f in destination.iterdir()} == original

        old = ["docker", "compose", "-f", str(destination / compose.name)]
        subprocess.run([*old, "up", "-d"], cwd=destination, check=True)
        rejected(archive, "请先停止目标项目")
        subprocess.run([*old, "stop", "-t", "1"], cwd=destination, check=True)

        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            rejected(archive, "选择空闲端口", "--port", str(occupied.getsockname()[1]))

        damaged = outputs / "corrupt.tar.gz"
        with tarfile.open(archive) as src, tarfile.open(damaged, "w:gz") as dst:
            for member in src:
                if member.name.endswith("/parsehub-admin.db"):
                    # Preserve the SQLite header so the integrity check also exercises its error path.
                    bad = b"SQLite format 3\x00" + bytes(4096)
                    member.size = len(bad)
                    dst.addfile(member, io.BytesIO(bad))
                else:
                    dst.addfile(member, src.extractfile(member) if member.isfile() else None)
        rejected(damaged, "快照完整性检查失败")

        # The archive embeds the other (stopped) project's name. Resolve the
        # destination from its own .env, including when no service container remains.
        subprocess.run([*old, "rm", "-f"], cwd=destination, check=True)
        with tarfile.open(archive) as tar:
            original_manifest = tar.extractfile("./MANIFEST").read().decode()
            original_app = tar.extractfile("./app.tar.gz").read()
            snapshot = tar.extractfile("./parsehub-admin.db").read()

        def repack(name, manifest, application):
            package = outputs / name
            with tarfile.open(package, "w:gz") as tar:
                for filename, data in [
                    ("MANIFEST", manifest.encode()),
                    ("app.tar.gz", application),
                    ("parsehub-admin.db", snapshot),
                ]:
                    member = tarfile.TarInfo("./" + filename)
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
            return package

        # Failure after the deploy files have been installed must restore them,
        # including files that did not exist at the destination before restore.
        ro_app = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(original_app)) as src, tarfile.open(fileobj=ro_app, mode="w:gz") as dst:
            for member in src:
                if member.name.endswith("/compose.prod.yaml"):
                    data = src.extractfile(member).read().replace(b"admin-data:/data]", b"admin-data:/data:ro]")
                    member.size = len(data)
                    dst.addfile(member, io.BytesIO(data))
                else:
                    dst.addfile(member, src.extractfile(member) if member.isfile() else None)
        rejected(repack("readonly.tgz", original_manifest, ro_app.getvalue()), "readonly")
        read = """
import os,sqlite3
db = sqlite3.connect(os.environ["PARSEHUB_ADMIN_DB_PATH"])
print(db.execute("SELECT value FROM marker").fetchone()[0])
"""

        def marker(project):
            return subprocess.check_output(
                compose_cmd(project, "run", "--rm", "-T", "parsehub-api", "python", "-c", read), text=True
            ).strip()

        assert marker(projects[2]) == projects[2]

        legacy = repack(
            "legacy.tgz",
            original_manifest.replace("manifest_version=2\n", "").replace(
                f"host_port={published_port}", "host_port=8000"
            ),
            original_app,
        )
        for package, override in [(archive, None), (legacy, None), (legacy, free_port())]:
            args = ["--port", override] if override else []
            result = restore(package, *args)
            assert result.returncode == 0, (result.stdout, result.stderr)
            cid = subprocess.check_output(
                [*old, "-p", projects[2], "ps", "--status", "running", "-q", "parsehub-api"], cwd=destination, text=True
            ).strip()
            assert cid, (result.stdout, result.stderr)
            info = json.loads(subprocess.check_output(["docker", "inspect", cid]))
            assert info[0]["NetworkSettings"]["Ports"]["8000/tcp"] == [
                {"HostIp": "127.0.0.1", "HostPort": override or (published_port if package == archive else source_port)}
            ]
            assert (destination / "marker").read_text() == "new source"
            assert (destination / "marker").stat().st_mode & 0o777 == 0o644
            assert (destination / ".env").stat().st_mode & 0o777 == 0o600
            subprocess.run([*old, "-p", projects[2], "stop", "-t", "1"], cwd=destination, check=True)
            assert f"COMPOSE_PROJECT_NAME={projects[2]}" in (destination / ".env").read_text().splitlines()
        assert marker(projects[2]) == projects[1]
        assert marker(projects[0]) == projects[0]
    finally:
        for project in projects:
            subprocess.run(compose_cmd(project, "down", "-v", "--remove-orphans"), check=True)
