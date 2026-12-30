# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
# The CUDA versions shared-workflows release/26.12 builds conda packages and wheels in.
RELEASE_BUILD_CUDA = {"12.9.2", "13.4.3"}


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
    assert candidate_rows == [
        row for row in build_rows if row["CUDA_VER"] in RELEASE_BUILD_CUDA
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
            and row["CUDA_VER"] in RELEASE_BUILD_CUDA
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


def test_candidate_images_use_only_the_release_build_cuda_versions():
    # Release builds run in the CUDA versions shared-workflows pins, not the newest
    # image ci-imgs publishes; a newer minor (13.5.0 on release/26.12) is not built.
    result = _candidate_rows(
        ["3.12"], ["12.2.2", "12.9.2", "13.0.3", "13.10.0", "13.4.3", "13.5.0"]
    )
    assert result.returncode == 0, result.stderr
    rows = json.loads(result.stdout)["include"]
    assert {(row["IMAGE_REPO"], row["CUDA_VER"]) for row in rows} == {
        ("ci-conda", "12.9.2"),
        ("ci-conda", "13.4.3"),
        ("ci-wheel", "12.9.2"),
        ("ci-wheel", "13.4.3"),
    }
    assert {row["ARCH"] for row in rows} == {"amd64", "arm64"}


def test_candidate_matrix_fails_when_a_release_build_cuda_is_missing():
    result = _candidate_rows(["3.12"], ["12.9.2", "13.5.0"])
    assert result.returncode != 0
    assert "candidate CUDA 13.4.3" in result.stderr
    assert result.stdout == ""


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
