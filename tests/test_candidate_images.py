# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import gzip
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_candidate_matrix_preserves_package_build_os_and_defers_test_images():
    env = {
        **os.environ,
        "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        "BUILD_TYPE": "branch",
        "GITHUB_REF": "refs/heads/main",
    }
    production = subprocess.run(
        ["yq", "-o", "json", "matrix.yaml"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    production = subprocess.run(
        ["jq", "-c", 'include "ci/compute-matrix"; compute_matrix(.)'],
        input=production.stdout,
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    candidate = subprocess.run(
        ["bash", "ci/compute-candidate-matrix.sh"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    production_rows = [
        {
            **{
                key: value
                for key, value in row.items()
                if key not in {"ARCHES", "PR_CACHE_IMAGE_NAME"}
            },
            "ARCH": arch,
        }
        for row in json.loads(production.stdout)["include"]
        for arch in row["ARCHES"]
    ]
    candidate_rows = json.loads(candidate.stdout)["include"]
    build_rows = [
        row
        for row in production_rows
        if row["IMAGE_REPO"] != "citestwheel"
        and row["LINUX_VER"] == "rockylinux8"
        and row["PYTHON_VER"] == "3.12"
    ]
    newest = {
        (row["IMAGE_REPO"], row["CUDA_VER"].split(".")[0]): max(
            (
                other["CUDA_VER"]
                for other in build_rows
                if other["IMAGE_REPO"] == row["IMAGE_REPO"]
                and other["CUDA_VER"].split(".")[0] == row["CUDA_VER"].split(".")[0]
            ),
            key=lambda version: tuple(int(part) for part in version.split(".")),
        )
        for row in build_rows
    }
    assert candidate_rows == [
        row
        for row in build_rows
        if row["CUDA_VER"] == newest[(row["IMAGE_REPO"], row["CUDA_VER"].split(".")[0])]
    ]
    assert len(candidate_rows) < len(production_rows)
    assert all(row["IMAGE_REPO"] != "citestwheel" for row in candidate_rows)
    assert {row["LINUX_VER"] for row in candidate_rows} == {"rockylinux8"}
    assert {row["IMAGE_REPO"] for row in candidate_rows} == {"ci-conda", "ci-wheel"}
    assert {row["LINUX_VER"] for row in production_rows} == {
        "rockylinux8",
        "ubuntu22.04",
        "ubuntu24.04",
        "ubuntu26.04",
    }
    for image_repo in ("ci-conda", "ci-wheel"):
        dimensions = ("ARCH", "CUDA_VER", "PYTHON_VER")
        assert {
            tuple(row[key] for key in dimensions)
            for row in candidate_rows
            if row["IMAGE_REPO"] == image_repo
        } == {
            tuple(row[key] for key in dimensions)
            for row in production_rows
            if row["IMAGE_REPO"] == image_repo
            and row["PYTHON_VER"] == "3.12"
            and row["CUDA_VER"] == newest[(image_repo, row["CUDA_VER"].split(".")[0])]
        }
    assert {row["ARCH"] for row in candidate_rows} == {"amd64", "arm64"}


def _candidate_rows(python_versions, cuda_versions=None):
    matrix = yaml.safe_load((ROOT / "matrix.yaml").read_text())
    matrix["PYTHON_VER"] = python_versions
    if cuda_versions is not None:
        matrix["CUDA_VER"] = cuda_versions
    return subprocess.run(
        ["jq", "-c", 'include "ci/compute-matrix"; compute_candidate_matrix(.)'],
        input=json.dumps(matrix),
        cwd=ROOT,
        env={
            **os.environ,
            "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
            "BUILD_TYPE": "branch",
        },
        check=False,
        capture_output=True,
        text=True,
    )


def test_candidate_images_only_use_python_3_12():
    result = _candidate_rows(["3.10", "3.12", "3.13", "3.15t"])
    assert result.returncode == 0
    rows = json.loads(result.stdout)["include"]
    assert {row["IMAGE_REPO"] for row in rows} == {"ci-conda", "ci-wheel"}
    assert {row["PYTHON_VER"] for row in rows} == {"3.12"}


def test_candidate_images_use_the_newest_cuda_of_each_major_version():
    # Release builds run in the newest CUDA of each major version; older minors
    # would be built and verified without any release build running in them.
    result = _candidate_rows(
        ["3.12"], ["12.2.2", "12.9.2", "13.0.3", "13.10.0", "13.4.3"]
    )
    assert result.returncode == 0, result.stderr
    rows = json.loads(result.stdout)["include"]
    assert {(row["IMAGE_REPO"], row["CUDA_VER"]) for row in rows} == {
        ("ci-conda", "12.9.2"),
        ("ci-conda", "13.10.0"),
        ("ci-wheel", "12.9.2"),
        ("ci-wheel", "13.10.0"),
    }
    assert {row["ARCH"] for row in rows} == {"amd64", "arm64"}


def test_candidate_matrix_fails_without_python_3_12():
    result = _candidate_rows(["3.13", "3.14"])
    assert result.returncode != 0
    assert "candidate Python 3.12" in result.stderr
    assert result.stdout == ""


def test_candidate_planning_needs_no_github_cache_context():
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GITHUB_REPOSITORY", "GITHUB_REF", "CACHE_REF_HASH"}
    }
    environment["RAPIDS_VERSION_MAJOR_MINOR"] = "26.12"
    command = ["bash", "ci/compute-candidate-matrix.sh"]
    planned = subprocess.check_output(command, cwd=ROOT, env=environment, text=True)
    dispatched = subprocess.check_output(
        command,
        cwd=ROOT,
        env={
            **environment,
            "GITHUB_REPOSITORY": "rapidsai/ci-imgs",
            "GITHUB_REF": "refs/heads/release-test-build-system-enrollment",
            "CACHE_REF_HASH": "f" * 32,
        },
        text=True,
    )
    assert planned == dispatched
    for row in json.loads(planned)["include"]:
        assert "PR_CACHE_IMAGE_NAME" not in row
        assert row["MAIN_CACHE_IMAGE_NAME"].startswith(
            f"rapidsai/{row['IMAGE_REPO']}:cuda"
        )


@pytest.mark.parametrize(
    "build_type,repository,ref,ref_name",
    [
        ("branch", "rapidsai/ci-imgs", "refs/heads/main", "main"),
        ("branch", "rapidsai/ci-imgs", "refs/heads/feature/foo", "feature/foo"),
        ("branch", "rapidsai/ci-imgs", "refs/heads/feature-foo", "feature-foo"),
        ("pull-request", "rapidsai/ci-imgs", "refs/pull/486/merge", "486/merge"),
        ("branch", "someone/ci-imgs", "refs/heads/feature/foo", "feature/foo"),
    ],
)
def test_publication_cache_uses_main_or_repository_and_full_ref(
    tmp_path, build_type, repository, ref, ref_name
):
    import hashlib

    binaries = tmp_path / "bin"
    binaries.mkdir()
    version = binaries / "rapids-version-major-minor"
    version.write_text("#!/bin/sh\nprintf '26.12\\n'\n")
    version.chmod(0o755)
    rows = json.loads(
        subprocess.check_output(
            ["bash", "ci/compute-matrix.sh"],
            cwd=ROOT,
            env={
                **os.environ,
                "PATH": f"{binaries}:{os.environ['PATH']}",
                "BUILD_TYPE": build_type,
                "GITHUB_REPOSITORY": repository,
                "GITHUB_REF": ref,
                "GITHUB_REF_NAME": ref_name,
            },
            text=True,
        )
    )["include"]
    digest = hashlib.sha256(f"{repository}:{ref}".encode()).hexdigest()[:32]
    for row in rows:
        if build_type == "branch" and ref == "refs/heads/main":
            assert row["PR_CACHE_IMAGE_NAME"] == row["MAIN_CACHE_IMAGE_NAME"]
        else:
            assert row["PR_CACHE_IMAGE_NAME"].startswith(
                f"rapidsai/staging:{row['IMAGE_REPO']}-ref-{digest}-cuda"
            )
            assert row["PR_CACHE_IMAGE_NAME"] != row["MAIN_CACHE_IMAGE_NAME"]


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
@pytest.mark.parametrize("image_repo", ["ci-conda", "ci-wheel", "citestwheel"])
@pytest.mark.parametrize("python_version", ["3.14", "3.15t"])
def test_archive_retains_real_bytes_and_frozen_identity(
    tmp_path, arch, image_repo, python_version
):
    archive = tmp_path / ".release-candidate-artifacts/container"
    archive.mkdir(parents=True)
    (archive / "image.tar").write_bytes(b"original OCI archive bytes")
    image = f"rapidsai/{image_repo}:26.12-cuda13.3.0-rockylinux8-py{python_version}"
    subprocess.run(
        ["bash", str(ROOT / "ci/prepare-candidate-image.sh")],
        cwd=tmp_path,
        env={
            **os.environ,
            "ARCH": arch,
            "IMAGE_NAME": image,
            "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        },
        check=True,
    )
    assert (
        gzip.decompress(
            (
                archive
                / f"image-{image_repo}-26.12-cuda13.3.0-rockylinux8-py{python_version}-{arch}.tar.gz"
            ).read_bytes()
        )
        == b"original OCI archive bytes"
    )
    assert json.loads((archive / "package-identity.json").read_text()) == {
        "ecosystem": "container",
        "name": f"docker.io/rapidsai/{image_repo}",
        "version": "26.12",
        "build": f"26.12-cuda13.3.0-rockylinux8-py{python_version}-{arch}",
        "platform": f"linux/{arch}",
    }


def test_all_candidate_matrix_archives_have_unique_catalog_paths(tmp_path):
    environment = {
        **os.environ,
        "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        "BUILD_TYPE": "branch",
    }
    matrix = subprocess.run(
        ["bash", "ci/compute-candidate-matrix.sh"],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    paths = []
    for index, row in enumerate(json.loads(matrix.stdout)["include"]):
        work = tmp_path / str(index)
        archive = work / ".release-candidate-artifacts/container"
        archive.mkdir(parents=True)
        (archive / "image.tar").write_bytes(b"OCI archive")
        subprocess.run(
            ["bash", str(ROOT / "ci/prepare-candidate-image.sh")],
            cwd=work,
            env={
                **environment,
                "ARCH": row["ARCH"],
                "IMAGE_NAME": row["IMAGE_NAME"],
            },
            check=True,
            capture_output=True,
        )
        files = list(archive.glob("*.tar.gz"))
        assert len(files) == 1
        paths.append(files[0].name)
    assert len(paths) == len(json.loads(matrix.stdout)["include"])
    assert len(set(paths)) == len(paths), (
        "different images collide in the train catalog"
    )


@pytest.mark.parametrize(
    "image,arch",
    [
        ("rapidsai/ci-wheel:latest", "amd64"),
        ("evil/image:tag", "amd64"),
        ("rapidsai/ci-conda:26.12-cuda13.3.0-rockylinux8-py3.15tt", "amd64"),
        ("rapidsai/ci-conda:26.12-cuda13.3.0-ubuntu24.04-py3.14", "x86"),
    ],
)
def test_unknown_or_mutable_image_identity_is_rejected(tmp_path, image, arch):
    result = subprocess.run(
        ["bash", str(ROOT / "ci/prepare-candidate-image.sh")],
        cwd=tmp_path,
        env={
            **os.environ,
            "ARCH": arch,
            "IMAGE_NAME": image,
            "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert not (tmp_path / ".release-candidate-artifacts").exists()


def test_candidate_workflow_never_logs_in_pushes_or_exports_registry_cache():
    workflow = yaml.safe_load((ROOT / ".github/workflows/build.yaml").read_text())
    for job in workflow["jobs"].values():
        assert "secrets" not in job
        assert job["permissions"].get("packages", "read") == "read"
        for step in job["steps"]:
            assert "docker/login-action" not in step.get("uses", "")
            if "docker/build-push-action" in step.get("uses", ""):
                assert step["with"]["push"] is False
                assert step["with"]["cache-to"] == "${{ steps.cache.outputs.cache-to }}"
                assert "steps.cache.outputs.cache-from" in step["with"]["cache-from"]
                assert "steps.cache.outputs.use-cache" in step["with"]["cache-from"]
                assert step["with"]["outputs"].startswith("type=oci,")
                assert step["with"]["context"] == "context"
    assert "container:ci-images" in (ROOT / ".github/workflows/build.yaml").read_text()


def _digest(tag):
    """A stand-in digest the train would record for one base tag."""
    import hashlib

    return f"{tag}@sha256:{hashlib.sha256(tag.encode()).hexdigest()}"


MIRROR_TAGS = {
    "ci-conda": {
        "CUDA_BASE_IMAGE": "docker.io/nvidia/cuda:13.3.0-base-ubuntu22.04",
        "MINIFORGE_BASE_IMAGE": "docker.io/condaforge/miniforge3:26.9.4-0",
    },
    "ci-wheel": {"BASE_IMAGE": "docker.io/nvidia/cuda:13.3.0-devel-rockylinux8"},
    "citestwheel": {"CUDA_BASE_IMAGE": "docker.io/nvidia/cuda:13.3.0-base-ubuntu22.04"},
}


def _mirror_build_args(tmp_path, image_repo, bases):
    output_file = tmp_path / "github-output"
    env = {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "GITHUB_OUTPUT": str(output_file),
        "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        "CUDA_VER": "13.3.0",
        "LINUX_VER": "rockylinux8" if image_repo == "ci-wheel" else "ubuntu22.04",
        "PYTHON_VER": "3.14",
        "ARCH": "amd64",
        "IMAGE_REPO": image_repo,
        "CANDIDATE_IMAGE_MIRROR": "true",
    }
    if bases is not None:
        env["CANDIDATE_BASE_IMAGES"] = (
            bases if isinstance(bases, str) else json.dumps(bases)
        )
    result = subprocess.run(
        ["bash", "ci/compute-build-args.sh"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, output_file


@pytest.mark.parametrize("image_repo", sorted(MIRROR_TAGS))
def test_candidate_build_args_use_the_trains_base_image_digests(tmp_path, image_repo):
    # The release train records each base image's digest; the build takes exactly those and resolves nothing.
    bases = {
        argument: _digest(tag) for argument, tag in MIRROR_TAGS[image_repo].items()
    }
    result, output_file = _mirror_build_args(tmp_path, image_repo, bases)
    assert result.returncode == 0, result.stderr

    output = output_file.read_text()
    args_block = output.split("ARGS<<EOT\n", maxsplit=1)[1].split(
        "\nEOT\n", maxsplit=1
    )[0]
    args = {
        key: value.rstrip()
        for key, value in (
            line.split("=", maxsplit=1) for line in args_block.splitlines()
        )
    }
    for key, value in bases.items():
        assert args[key] == value
    if image_repo == "citestwheel":
        versions = yaml.safe_load((ROOT / "versions.yaml").read_text())
        assert (
            args["GHA_TOOLS_BOOTSTRAP_VERSION"]
            == versions["GHA_TOOLS_BOOTSTRAP_VERSION"]
        )
        assert (
            args["GHA_TOOLS_BOOTSTRAP_SHA256"] == versions["GHA_TOOLS_BOOTSTRAP_SHA256"]
        )
    if image_repo == "ci-wheel":
        assert f"BASE_IMAGE={bases['BASE_IMAGE']}" in output
    assert "dockerhub.nvidia.com" not in output


GOOD = {argument: _digest(tag) for argument, tag in MIRROR_TAGS["ci-conda"].items()}


@pytest.mark.parametrize(
    ("bases", "message"),
    [
        (None, "CANDIDATE_BASE_IMAGES"),
        ("not json", "CANDIDATE_BASE_IMAGES"),
        ({"CUDA_BASE_IMAGE": GOOD["CUDA_BASE_IMAGE"]}, "base images"),
        ({**GOOD, "EXTRA_IMAGE": GOOD["CUDA_BASE_IMAGE"]}, "base images"),
        (
            {**GOOD, "CUDA_BASE_IMAGE": MIRROR_TAGS["ci-conda"]["CUDA_BASE_IMAGE"]},
            "base images",
        ),
        (
            {
                **GOOD,
                "CUDA_BASE_IMAGE": "docker.io/nvidia/cuda:13.3.0-devel-ubuntu22.04@sha256:"
                + "a" * 64,
            },
            "base images",
        ),
        (
            {
                **GOOD,
                "CUDA_BASE_IMAGE": MIRROR_TAGS["ci-conda"]["CUDA_BASE_IMAGE"]
                + "@sha256:abc",
            },
            "base images",
        ),
    ],
)
def test_candidate_build_args_fail_without_the_trains_exact_base_images(
    tmp_path, bases, message
):
    result, output_file = _mirror_build_args(tmp_path, "ci-conda", bases)
    assert result.returncode != 0
    assert message in result.stderr
    assert not output_file.exists()


def _base_images(row, versions=None):
    versions = versions or yaml.safe_load((ROOT / "versions.yaml").read_text())
    return subprocess.run(
        [
            "jq",
            "-c",
            "--argjson",
            "versions",
            json.dumps(versions),
            'include "ci/compute-matrix"; candidate_base_images($versions)',
        ],
        input=json.dumps(row),
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("image_repo", sorted(MIRROR_TAGS))
def test_candidate_base_images_names_each_rows_base_tags(image_repo):
    # The release planner calls this at the frozen ci-imgs commit to record the digests in the train.
    row = {
        "IMAGE_REPO": image_repo,
        "CUDA_VER": "13.3.0",
        "LINUX_VER": "rockylinux8" if image_repo == "ci-wheel" else "ubuntu22.04",
    }
    result = _base_images(row)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == MIRROR_TAGS[image_repo]


@pytest.mark.parametrize(
    ("row", "versions"),
    [
        (
            {
                "IMAGE_REPO": "ci-unknown",
                "CUDA_VER": "13.3.0",
                "LINUX_VER": "ubuntu22.04",
            },
            None,
        ),
        (
            {
                "IMAGE_REPO": "ci-conda",
                "CUDA_VER": "13.3.0",
                "LINUX_VER": "ubuntu22.04",
            },
            {"MINIFORGE_VER": ""},
        ),
        ({"IMAGE_REPO": "ci-conda", "LINUX_VER": "ubuntu22.04"}, None),
    ],
)
def test_candidate_base_images_refuse_what_they_cannot_name(row, versions):
    assert _base_images(row, versions).returncode != 0


def test_normal_build_args_need_no_base_image_digests(tmp_path):
    env = {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        "CUDA_VER": "13.3.0",
        "LINUX_VER": "ubuntu22.04",
        "PYTHON_VER": "3.14",
        "ARCH": "amd64",
        "IMAGE_REPO": "ci-conda",
    }
    env.pop("CANDIDATE_BASE_IMAGES", None)
    result = subprocess.run(
        ["bash", "ci/compute-build-args.sh"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_citestwheel_declares_frozen_gha_tools_build_arguments_before_use():
    dockerfile = (ROOT / "citestwheel.Dockerfile").read_text()
    install_tools = dockerfile.index("/tmp/build-scripts/install-tools")

    for name in ("GHA_TOOLS_BOOTSTRAP_SHA256", "GHA_TOOLS_BOOTSTRAP_VERSION"):
        declaration = f"ARG {name}=notset"
        assert declaration in dockerfile
        assert dockerfile.index(declaration) < install_tools

    first_install = dockerfile.index("/tmp/build-scripts/install-tools")
    assert dockerfile.rfind(
        "GHA_TOOLS_SHA256=${GHA_TOOLS_BOOTSTRAP_SHA256}", 0, first_install
    ) > dockerfile.index("RUN ")
    assert dockerfile.rfind(
        "GHA_TOOLS_VERSION=${GHA_TOOLS_BOOTSTRAP_VERSION}", 0, first_install
    ) > dockerfile.index("RUN ")


def test_normal_build_args_and_dockerfile_defaults_keep_public_images(tmp_path):
    env = {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        "RAPIDS_VERSION_MAJOR_MINOR": "26.12",
        "CUDA_VER": "13.3.0",
        "LINUX_VER": "ubuntu22.04",
        "PYTHON_VER": "3.14",
        "ARCH": "amd64",
        "IMAGE_REPO": "ci-conda",
        "CANDIDATE_IMAGE_MIRROR": "false",
    }
    subprocess.run(["bash", "ci/compute-build-args.sh"], cwd=ROOT, env=env, check=True)
    output = (tmp_path / "github-output").read_text()
    assert "dockerhub.nvidia.com" not in output
    assert "MINIFORGE_BASE_IMAGE=" not in output
    assert "CUDA_BASE_IMAGE=" not in output

    assert (
        "ARG MINIFORGE_BASE_IMAGE=condaforge/miniforge3:${MINIFORGE_VER}"
        in (ROOT / "ci-conda.Dockerfile").read_text()
    )
    assert (
        "ARG BASE_IMAGE=nvidia/cuda:${CUDA_VER}-devel-${LINUX_VER}"
        in (ROOT / "ci-wheel.Dockerfile").read_text()
    )
    assert (
        "ARG CUDA_BASE_IMAGE=nvidia/cuda:${CUDA_VER}-base-${LINUX_VER}"
        in (ROOT / "citestwheel.Dockerfile").read_text()
    )


def test_candidate_workflow_syncs_wheel_environment_from_selected_base_image():
    workflow = yaml.safe_load((ROOT / ".github/workflows/build.yaml").read_text())
    job = workflow["jobs"]["candidate-images"]
    buildx = next(
        step for step in job["steps"] if "setup-buildx-action" in step.get("uses", "")
    )
    args = next(step for step in job["steps"] if step.get("id") == "args")
    sync = next(
        step
        for step in job["steps"]
        if step.get("name") == "Preserve the CI wheel base environment"
    )

    assert "driver-opts" not in buildx["with"]
    assert buildx["with"]["buildkitd-config"] == "/etc/buildkit/buildkitd.toml"
    assert buildx["with"]["buildkitd-flags"] == "--debug"
    assert args["env"]["CANDIDATE_IMAGE_MIRROR"] == "true"
    assert sync["env"]["BASE_IMAGE"] == "${{ steps.args.outputs.BASE_IMAGE }}"
    assert "${BASE_IMAGE}" in sync["run"]


def test_candidate_matrix_checks_host_config_before_expanding_image_matrix():
    workflow = yaml.safe_load((ROOT / ".github/workflows/build.yaml").read_text())
    steps = workflow["jobs"]["candidate-matrix"]["steps"]
    check_index = next(
        index
        for index, step in enumerate(steps)
        if step.get("run") == "ci/check-candidate-buildkit-config.sh"
    )
    matrix_index = next(
        index
        for index, step in enumerate(steps)
        if step.get("run") == "ci/resolve-candidate-train.sh"
    )

    assert check_index < matrix_index


@pytest.mark.parametrize("readable", [True, False])
def test_candidate_buildkit_config_check_is_fail_closed(tmp_path, readable):
    config = tmp_path / "buildkitd.toml"
    if readable:
        config.write_text(
            '[registry."docker.io"]\nmirrors = ["https://mirror.invalid"]\n'
        )
        config.chmod(0o600)

    result = subprocess.run(
        ["bash", str(ROOT / "ci/check-candidate-buildkit-config.sh")],
        env={**os.environ, "CANDIDATE_BUILDKIT_CONFIG": str(config)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode == 0) is readable
    assert "mirror.invalid" not in result.stdout + result.stderr
